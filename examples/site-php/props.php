<?php
/*
 * REFERENCE EXAMPLE — not runnable on its own.
 * This endpoint is the website side of the voice tools. It depends on the site's own private libraries
 * (everything under ../lib/, ../green-api-wa.php, ../bin/aicall-trimite.php, the data/ files), which are NOT part
 * of this repository (lib/shared.php is required outright; most other calls are guarded with function_exists()).
 * To use it you must supply your own listing source, WhatsApp sender and job queue. Read it as the contract the engine expects:
 * request fields, the server-side whitelist of listing fields, the JSON it returns.
 * Configuration read from the environment: AICALL_SITE_BASE, AICALL_LINE_MAIN, AICALL_LINE_DEMO, AICALL_WA_LINE_SLUG.
 */
/**
 * /aicall/props.php — proprietățile King pentru asistentul vocal (GPT-Live pe VPS și ElevenLabs), ca „unealtă” în timpul apelului.
 * Asistentul e legat la baza de date a anunțurilor: găsește orice proprietate de pe site
 * după cod, nume, preț sau număr de camere. LIMITE: nu oferă telefonul, e-mailul, numele proprietarului sau adresa
 * exactă. Poate spune strada și numărul, nu numărul apartamentului. Etajul se spune.
 *
 * Limitele sunt pe SERVER (listă albă de câmpuri + curățarea descrierii) — câmpurile interzise nu ajung niciodată la AI.
 * POST/GET JSON: {cod?, text?, tranzactie?, tip?, camere?, pret_min?, pret_max?, zona?, inactive?}  → {ok, total, rezultate[]}
 * Autentificare: Bearer <data/secrets/aicall_ingest.key> (aceeași cheie ca op=ingest) sau X-Aicall-Key. Comutator: aicall_props.
 */
date_default_timezone_set('Europe/Bucharest');
$SITE = rtrim((string)(getenv('AICALL_SITE_BASE') ?: ('https://' . ($_SERVER['HTTP_HOST'] ?? 'example.com'))), '/');   // public base URL of the site
$SITE_HOST = (string)preg_replace('~^https?://~', '', $SITE);
$AI_LINE = (string)(getenv('AICALL_WA_LINE_SLUG') ?: 'ai');   // roster slug of the WhatsApp line the assistant sends from
header('Content-Type: application/json; charset=utf-8'); header('Cache-Control: no-store'); header('X-Robots-Tag: noindex, nofollow');
/* 18.12 faptele uneltelor, structurat, pentru /aicall/ */
function aip_fact(array $f): void { @file_put_contents(__DIR__ . '/../data/crm/aicall/_oferte.jsonl', json_encode(['t' => time()] + $f, JSON_UNESCAPED_UNICODE) . "\n", FILE_APPEND | LOCK_EX); }
function aip_out($a, int $c = 200): void { http_response_code($c); echo json_encode($a, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES); exit; }

@require_once __DIR__ . '/../lib/king-flag.php';
if (function_exists('king_flag_get') && !king_flag_get('aicall_props', true)) aip_out(['ok' => false, 'error' => 'oprit'], 503);
$key = trim((string)@file_get_contents(__DIR__ . '/../data/secrets/aicall_ingest.key'));
$hdr = (string)($_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '');
if ($hdr === '' && !empty($_SERVER['HTTP_X_AICALL_KEY'])) $hdr = 'Bearer ' . (string)$_SERVER['HTTP_X_AICALL_KEY'];
if ($key === '' || !hash_equals('Bearer ' . $key, $hdr)) aip_out(['ok' => false, 'error' => 'auth'], 401);

require_once __DIR__ . '/../lib/shared.php';
@require_once __DIR__ . '/../lib/king-price-king.php';
@require_once __DIR__ . '/../lib/king-agent-presence.php';   // 18.12: agentul anuntului (king_prop_agent_identity)
$in = json_decode((string)file_get_contents('php://input'), true);
if (!is_array($in)) $in = [];
$in += $_GET;
if (isset($in['parameters']) && is_array($in['parameters'])) $in = $in['parameters'] + $in;   // unele motoare trimit argumentele împachetate

$fold = static function (string $s): string {
    $s = mb_strtolower(strtr($s, ['ă'=>'a','â'=>'a','î'=>'i','ș'=>'s','ş'=>'s','ț'=>'t','ţ'=>'t','Ă'=>'a','Â'=>'a','Î'=>'i','Ș'=>'s','Ş'=>'s','Ț'=>'t','Ţ'=>'t']), 'UTF-8');
    return trim((string)preg_replace('/\s+/u', ' ', $s));
};
/* descrierea fără date personale și fără adresa exactă: telefoane, emailuri, linkuri, propozițiile cu etaj / apartament / bloc / scară / interfon */
$curata = static function (string $t): string {
    $t = html_entity_decode(strip_tags($t), ENT_QUOTES, 'UTF-8');
    $t = (string)preg_replace('/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/iu', '', $t);
    $t = (string)preg_replace('#https?://\S+|www\.\S+#iu', '', $t);
    $t = (string)preg_replace('/(?:\+?4?0)?[\s.\-]?0?7\d{2}[\s.\-]?\d{3}[\s.\-]?\d{3}|\b0[23]\d{1,2}[\s.\-]?\d{3}[\s.\-]?\d{3,4}\b/u', '', $t);
    $parts = preg_split('/(?<=[.!?\n])\s+/u', $t) ?: [];
    $parts = array_filter($parts, static fn($p) => !preg_match('/\b(ap\.|apartamentul\s+(nr|num)|\bap\s*\d|bloc\w*|\bbl\.|scar\w*|\bsc\.|interfon|cod\s+acces|telefon|contact|sunati|whatsapp|proprietar\w*\s+(dl|d-?na|domn)|id\s+oferta)\b/iu', $p));
    $t = trim((string)preg_replace('/[ \t]+/u', ' ', implode(' ', $parts)));
    return mb_substr($t, 0, 1200, 'UTF-8');
};
$lista = static function ($v): array {   // dotari_* = {"Grup":["a","b"]} → ["a","b"] unice
    if (is_string($v)) $v = json_decode($v, true);
    $o = []; if (is_array($v)) array_walk_recursive($v, static function ($x) use (&$o) { if (is_scalar($x) && trim((string)$x) !== '') $o[trim((string)$x)] = 1; });
    return array_slice(array_keys($o), 0, 25);
};
/* LISTA ALBĂ: doar ce e aici poate ajunge la AI. Fără owner_*, landlord_id, ap, etaj*, bloc, scara, address_app/building/scara, memo_privat,
   private_notes_full, agent_opinion, commision*, contract_*, lat/lng exacte. Strada + număr = permis. */
/* 18.12 minutele pe jos până la metrou = aceleași ca pe card / filtrul hărții
   (data/crm/metro_walk_props.json; fără traseu: linia dreaptă până la cea mai apropiată intrare × 1,35, la 83,3 m/min) */
$metro_of = static function (array $p): ?array {
    static $W = null, $S = null;
    if ($W === null) { $W = json_decode((string)@file_get_contents(__DIR__ . '/../data/crm/metro_walk_props.json'), true) ?: []; }
    $e = $W[ltrim((string)($p['id'] ?? ''), 'P')] ?? null;
    if (is_array($e) && !empty($e['min'])) return ['min' => (int)$e['min'], 'statie' => (string)($e['station'] ?? '')];
    $la = (float)($p['lat'] ?? 0); $ln = (float)($p['lng'] ?? 0); if (!$la || !$ln) return null;
    if ($S === null) { $S = []; $md = json_decode((string)@file_get_contents(__DIR__ . '/../data/geo_cache/metro_v2.json'), true);
        foreach ((array)($md['elements'] ?? []) as $el) if (($el['type'] ?? '') === 'node' && isset($el['lat'], $el['lon']) && (($el['tags']['railway'] ?? '') === 'subway_entrance')) $S[] = [(float)$el['lat'], (float)$el['lon']]; }
    $best = PHP_FLOAT_MAX; foreach ($S as [$a, $b]) { $d = 6371000 * 2 * asin(sqrt(sin(deg2rad(($a - $la) / 2)) ** 2 + cos(deg2rad($la)) * cos(deg2rad($a)) * sin(deg2rad(($b - $ln) / 2)) ** 2)); if ($d < $best) $best = $d; }
    return $best < PHP_FLOAT_MAX ? ['min' => (int)ceil($best * 1.35 / 83.3), 'statie' => ''] : null;
};
$sigur = static function (array $p, bool $full) use ($curata, $lista, $metro_of): array {
    $nr = trim((string)($p['address_nr'] ?? $p['numar'] ?? ''));
    $str = trim((string)($p['strada'] ?? ''));
    if ($str !== '' && $nr !== '' && mb_stripos($str, $nr) === false) $str .= ' ' . $nr;
    $o = [
        'cod' => (string)($p['ref'] ?? ('P' . ($p['id'] ?? ''))),
        'disponibila' => ($p['status'] ?? '') === 'activ',
        'titlu' => trim((string)($p['title'] ?? '')),   // 18.12 titlul întreg
        /* 18.12*/
        'etaj' => ($_e = trim((string)($p['etaj_display'] ?? ''))) !== '' ? $_e : (($p['etaj'] ?? '') !== '' && $p['etaj'] !== null ? (is_numeric($p['etaj']) && (int)$p['etaj'] === 0 ? 'parter' : (string)$p['etaj']) . ((int)($p['etaje_cladire'] ?? 0) > 0 ? '/' . (int)$p['etaje_cladire'] : '') : ''),
        'tranzactie' => (string)($p['tranzactie'] ?? ''),
        'tip' => (string)($p['tip'] ?? ''),
        'pret' => (int)($p['pret_raw'] ?? 0), 'moneda' => (string)($p['moneda'] ?? 'EUR'),
        'pret_text' => (string)($p['pret'] ?? ''),
        'camere' => (int)($p['camere'] ?? 0), 'dormitoare' => (int)($p['dormitoare'] ?? 0), 'bai' => (int)($p['bai'] ?? 0),
        'suprafata_utila_mp' => (float)($p['suprafata'] ?? 0), 'suprafata_totala_mp' => (float)($p['suprafata_total'] ?? 0),
        'suprafata_teren_mp' => (float)($p['suprafata_teren'] ?? 0),
        /* toate suprafețele din fișă */
        'suprafata_balcoane_mp' => (float)($p['suprafata_balcon'] ?? 0), 'suprafata_terasa_mp' => (float)($p['suprafata_terasa'] ?? 0),
        'suprafata_gradina_mp' => (float)($p['suprafata_gradina'] ?? 0), 'suprafata_construita_mp' => (float)($p['suprafata_construita'] ?? 0),
        'suprafata_utila_totala_mp' => (float)($p['suprafata_utila_totala'] ?? 0),
        'compartimentare' => (string)($p['compartimentare'] ?? ''),
        'oras' => (string)($p['localitate'] ?? ''), 'zona' => (string)($p['zona'] ?? ''), 'strada_si_numar' => $str,
        'an_constructie' => (int)($p['an_constructie'] ?? 0) ?: null,
        'mobilat' => (string)($p['mobilat'] ?? ''), 'incalzire' => (string)($p['incalzire'] ?? ''),
        'balcoane' => (int)($p['balcoane'] ?? 0), 'parcari' => (int)($p['parcari'] ?? 0), 'garaje' => (int)($p['garaje'] ?? 0),
        'disponibil_de_la' => (string)($p['disponibility'] ?? ''),
        /* 18.12— agentul King, nu proprietarul */
        'agent' => ($_ai = function_exists('king_prop_agent_identity') ? king_prop_agent_identity($p) : [])['name'] ?? '',
        'agent_telefon' => (string)($_ai['disp'] ?? ''),
        'metrou_pe_jos' => ($m = $metro_of($p)) ? ($m['min'] . ' min' . ($m['statie'] !== '' ? ' până la ' . $m['statie'] : '')) : '',
        'pet_friendly' => !empty($p['pet_friendly']), 'bloc_nou' => !empty($p['new_building']), 'lift' => !empty($p['lift']),
        /* fără link: slug-ul anunțului conține etajul („…-etaj-8-…”, „…-parter-…”) — nu etajul */
    ];
    if ($full) {
        $o += [
            'orientare' => (string)($p['orientare'] ?? ''), 'confort' => (string)($p['confort'] ?? ''), 'climatizare' => (string)($p['climatizare'] ?? ''),
            'vecinatati' => (string)($p['vecinatati'] ?? $p['near_by_text'] ?? ''),
            'risc_seismic' => !empty($p['bulina']) ? 'are bulina' : '',
            'dotari' => $lista($p['dotari_dotari'] ?? []), 'finisaje' => $lista($p['dotari_finisaje'] ?? []), 'utilitati' => $lista($p['dotari_utilitati'] ?? []),
            'descriere' => $curata((string)($p['descriere'] ?? '')),
        ];
    }
    /* 
       prețul KING (lib/king-price-king.php, același cititor ca /anunt/), numărul de poze, video-ul și data adăugării */
    $pk = function_exists('king_price_king_public') ? king_price_king_public((string)($p['id'] ?? ''), (float)($p['pret_raw'] ?? 0)) : 0;
    if ($pk > 0) { $o['pret_portaluri'] = $o['pret']; $o['pret'] = $pk; $o['pret_text'] = str_replace((string)(int)$o['pret_portaluri'], (string)$pk, $o['pret_text'] ?? '');
        $o['nota_pret'] = 'Preț KING: ' . $pk . ' € prin noi; pe portaluri (imobiliare.ro, OLX, storia) apare ' . (int)$o['pret_portaluri'] . ' €. Proprietarul acceptă prețul mai mic doar prin King.'; }
    $o['poze'] = count(array_filter((array)(is_string($p['images'] ?? null) ? json_decode($p['images'], true) : ($p['images'] ?? []))));
    if (preg_match('~(?:embed/|watch\?v=|youtu\.be/)([\w-]{6,})~', (string)($p['video_embed'] ?? ''), $vm)) $o['video_youtube'] = 'https://www.youtube.com/watch?v=' . $vm[1];
    if (!empty($p['date_listed'])) $o['adaugat'] = date('d.m.Y H:i', strtotime((string)$p['date_listed']));
    if (!empty($p['date_modified'])) $o['actualizat'] = date('d.m.Y H:i', strtotime((string)$p['date_modified']));
    return array_filter($o, static fn($v) => $v !== '' && $v !== null && $v !== [] && $v !== 0 && $v !== 0.0);
};

$data = function_exists('king_props_cache_ro') ? king_props_cache_ro() : [];

/* În timpul apelului, asistentul trimite pe WhatsApp, de pe numărul agenției, ofertele despre care vorbește și îi spune omului
   că le-a trimis: {trimite:1, coduri:[P…], telefon} → câte un mesaj cu linkul anunțului (previzualizare), de pe linia
   agenției. Doar anunțuri ACTIVE, doar ce n-a primit deja (king_received_before), cel mult 5 pe cerere și 10 pe zi pe telefon. Comutator aicall_trimite_oferte */
/* AI-ul programează singur un apel înapoi, pe aceeași linie.
   Cel mult 3 pe zi către același număr; între 10 s și 24 h. Comutator aicall_suna_inapoi. */
if (!empty($in['suna_inapoi'])) {
    if (function_exists('king_flag_get') && !king_flag_get('aicall_suna_inapoi', true)) aip_out(['ok' => false, 'error' => 'Programarea apelurilor e oprită acum.']);
    $p9 = substr(preg_replace('/\D/', '', (string)($in['telefon'] ?? '')), -9);
    if (strlen($p9) !== 9) aip_out(['ok' => false, 'error' => 'Nu am numărul omului.']);
    $sec = (int)($in['peste_sec'] ?? 0);
    if ($sec < 10 || $sec > 86400) aip_out(['ok' => false, 'error' => 'Pot programa între 10 secunde și 24 de ore.']);
    $cf = __DIR__ . '/../data/crm/aicall/_suna_inapoi_' . date('Ymd') . '.json'; $C = json_decode((string)@file_get_contents($cf), true) ?: [];
    if ((int)($C[$p9] ?? 0) >= 3) aip_out(['ok' => false, 'error' => 'Am programat deja 3 apeluri azi către acest număr.']);
    $C[$p9] = (int)($C[$p9] ?? 0) + 1; @file_put_contents($cf, json_encode($C), LOCK_EX);
    @require_once __DIR__ . '/../lib/king-aicall-camp.php';
    $J = function_exists('king_aic_jobs_dir') ? king_aic_jobs_dir() : __DIR__ . '/../data/crm/aicall/_jobs'; $jid = 'j' . bin2hex(random_bytes(8));
    $lead = (string)($in['linie'] ?? '') === 'bt' ? 7 : 4;   // formarea + sunatul: ca telefonul să sune la ora cerută, nu cu 7 s mai târziu
    $job = ['job' => $jid, 'to' => '+40' . $p9, 'from' => in_array((string)($in['linie'] ?? ''), array_filter(['bt', (string)getenv('AICALL_LINE_MAIN'), (string)getenv('AICALL_LINE_DEMO')]), true) ? (string)$in['linie'] : 'bt',
        'voice' => preg_match('/^[a-z0-9\-]{2,20}$/', (string)($in['voce'] ?? '')) ? (string)$in['voce'] : 'marin',
        'objective' => !empty($in['reddit'])   /* 19.12 a sunat pe linia Reddit (Digi) cât era ocupat → îl sunăm noi înapoi */
            ? 'Îl suni înapoi: acum câteva minute a sunat pe numărul nostru de demo (cel din postarea de pe Reddit, r/programare) și linia era ocupată. Spune-i asta pe scurt („eram la telefon cu altcineva, acum sunt liber”) și întreabă cu ce îl ajuți. Te porți ca un agent imobiliar King: afli ce caută, cauți în anunțuri, oferi singur să-i trimiți pe WhatsApp ce găsești. Dacă întreabă cum funcționezi, explici scurt, fără chei, parole sau detalii de securitate. Nu promiți vizionări sau prețuri: pentru asta îl sună un coleg. Dacă nu are timp acum, îți ceri scuze și închei.'
            : 'Îl suni înapoi, cum ți-a cerut în apelul de adineauri' . (trim((string)($in['motiv'] ?? '')) !== '' ? ' (' . mb_substr(trim((string)$in['motiv']), 0, 200) . ')' : '') . '. Spune-i că revii cum ați stabilit și continuă de unde ați rămas.',
        'detalii' => '', 'who' => mb_substr(trim((string)($in['nume'] ?? '')), 0, 40), 'language' => 'ro', 'max' => 5, 'by' => !empty($in['reddit']) ? 'Reddit (a sunat cât era ocupat)' : 'AI (apel înapoi cerut)', 'ts' => time(), 'camp' => '', 'dupa' => time() + max(0, $sec - $lead)];
    @file_put_contents($J . '/' . $jid . '.json', json_encode($job, JSON_UNESCAPED_UNICODE), LOCK_EX);
    @file_put_contents(__DIR__ . '/../data/crm/aicall/_props.log', date('Y-m-d H:i:s') . ' | SUNA_INAPOI ' . substr($p9, 0, 3) . '***' . substr($p9, -3) . ' | peste ' . $sec . ' s | ' . $jid . "\n", FILE_APPEND | LOCK_EX);
    aip_out(['ok' => true, 'ora' => date('H:i:s', time() + $sec), 'nota' => 'Programat: te sun la ' . date('H:i:s', time() + $sec) . '. Spune-i omului ora, ia-ți la revedere scurt și spune „închid acum”.']);
}
if (!empty($in['trimite'])) {
    if (function_exists('king_flag_get') && !king_flag_get('aicall_trimite_oferte', true)) aip_out(['ok' => false, 'error' => 'Trimiterea pe WhatsApp e oprită acum.']);
    $p9 = substr(preg_replace('/\D/', '', (string)($in['telefon'] ?? '')), -9);
    if (strlen($p9) !== 9 || $p9[0] !== '7') aip_out(['ok' => false, 'error' => 'Nu am un număr de mobil pentru WhatsApp.']);
    $cods = is_array($in['coduri'] ?? null) ? $in['coduri'] : preg_split('/[\s,;]+/', (string)($in['coduri'] ?? ''));
    $ids = []; foreach ((array)$cods as $c) if (preg_match('/(\d{5,6})/', (string)$c, $m)) $ids[(int)$m[1]] = 1;
    $ids = array_slice(array_keys($ids), 0, 5);
    /* 18.12 și linkuri PUBLICE de pe site (articole, pagini), cel mult 2 */
    /* 18.12 „poze:P107155” în linkuri → pozele anunțului, în fundal (bin/aicall-trimite.php --poze) */
    $pz = []; if (preg_match_all('/poze\s*:?\s*P?(\d{6})/i', is_array($in['linkuri'] ?? null) ? implode(',', $in['linkuri']) : (string)($in['linkuri'] ?? ''), $pm)) $pz = array_slice(array_unique(array_map('intval', $pm[1])), 0, 2);
    if (is_string($in['linkuri'] ?? null)) $in['linkuri'] = preg_replace('/poze\s*:?\s*P?\d{6}/i', '', $in['linkuri']);
    /* 18.12 „video:P107155” în linkuri → linkul YouTube al anunțului King */
    $in['linkuri'] = preg_replace_callback('/video\s*:?\s*P?(\d{6})/i', static function ($m) use ($data) {
        foreach ((array)($data['properties'] ?? $data) as $q) if ((string)($q['id'] ?? '') === $m[1] && preg_match('~(?:embed/|watch\?v=|youtu\.be/)([\w-]{6,})~', (string)($q['video_embed'] ?? ''), $v)) return 'https://www.youtube.com/watch?v=' . $v[1];
        return ''; }, is_array($in['linkuri'] ?? null) ? implode(',', $in['linkuri']) : (string)($in['linkuri'] ?? ''));
    $lnk = []; foreach ((array)(is_array($in['linkuri'] ?? null) ? $in['linkuri'] : preg_split('/[\s,]+/', (string)($in['linkuri'] ?? ''))) as $u)
        if (preg_match('~^' . preg_quote($SITE, '~') . '/(?!admin|aicall|data|incarcari)[a-z0-9/_\-.]*$~i', trim((string)$u))) $lnk[trim((string)$u)] = 1;
        elseif (preg_match('~^https://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]{6,})~', trim((string)$u), $ym) && ($vk = (static function () use ($data, $ym) {   // 18.12— doar video-urile anunțurilor King
            foreach ((array)($data['properties'] ?? $data) as $q) if (strpos((string)($q['video_embed'] ?? ''), $ym[1]) !== false) return true; return false; })())) $lnk['https://www.youtube.com/watch?v=' . $ym[1]] = 1;
    $lnk = array_slice(array_keys($lnk), 0, 2); $lsent = [];
    /* 18.12 linia AI ($AI_LINE) */
    $aiwa = null; $lin = $AI_LINE;
    if (!function_exists('king_flag_get') || king_flag_get('aicall_wa_linia_ai', true)) { @require_once __DIR__ . '/../lib/king-agent-presence.php'; @require_once __DIR__ . '/../green-api-wa.php';
        $ra = function_exists('king_agent_roster') ? (king_agent_roster()[$AI_LINE] ?? null) : null;
        if (is_array($ra) && !empty($ra['wa_instance']) && !empty($ra['wa_token'])) $aiwa = $ra; }
    /* 18.12 de_la_agent → linia agentului anunțului */
    $agent_nm = '';
    if (!empty($in['de_la_agent']) && $in['de_la_agent'] !== 'false' && $ids) { @require_once __DIR__ . '/../lib/king-agent-presence.php';
        foreach ((array)($data['properties'] ?? $data) as $q) if ((int)($q['id'] ?? 0) === $ids[0]) {
            $ia = function_exists('king_prop_agent_identity') ? king_prop_agent_identity($q) : []; $rs = (string)($ia['slug'] ?? '');
            $rr = ($rs !== '' && function_exists('king_agent_roster')) ? (king_agent_roster()[$rs] ?? null) : null;
            if (is_array($rr) && !empty($rr['wa_instance']) && !empty($rr['wa_token']) && empty($rr['cont_oprit'])) { $aiwa = $rr; $lin = $rs; $agent_nm = (string)($ia['name'] ?? ''); }
            break; } }
    /* 19.12 apelantul de pe Reddit primește NUMAI de pe linia Andra (niciodată de pe numărul principal), cel mult 3 oferte pe zi
       de om și 50 pe zi pe toată linia Reddit. Comutator aicall_reddit_plafon. */
    $reddit = false;
    if (!function_exists('king_flag_get') || king_flag_get('aicall_reddit_plafon', true)) {
        foreach ((array)@glob(__DIR__ . '/../data/crm/aicall/call-*/call.json') as $f) {
            if ((int)@filemtime($f) < time() - 1800) continue;
            $cc = json_decode((string)@file_get_contents($f), true) ?: [];
            if (($cc['src'] ?? '') === 'reddit' && substr(preg_replace('/\D/', '', (string)($cc['brief']['to'] ?? '')), -9) === $p9) { $reddit = true; break; } } }
    if ($reddit) {
        @require_once __DIR__ . '/../lib/king-agent-presence.php'; @require_once __DIR__ . '/../green-api-wa.php';
        $ra = function_exists('king_agent_roster') ? (king_agent_roster()[$AI_LINE] ?? null) : null;
        if (!is_array($ra) || empty($ra['wa_instance']) || empty($ra['wa_token'])) aip_out(['ok' => false, 'error' => 'Trimiterea pe WhatsApp nu merge acum.']);
        $aiwa = $ra; $lin = $AI_LINE; $agent_nm = '';
        $RC = json_decode((string)@file_get_contents(__DIR__ . '/../data/crm/aicall/_trimise_' . date('Ymd') . '.json'), true) ?: [];
        if ((int)($RC[$p9] ?? 0) >= 3 || (int)($RC['_reddit'] ?? 0) >= 50)
            aip_out(['ok' => false, 'error' => 'Limita de azi pentru WhatsApp e atinsă. Spune-i omului, cu umor, că i-ai trimis destul azi și că pe ' . $SITE_HOST . ' vede toate anunțurile.']);
    }
    /* 21.12
       pe linia AI, către un om care n-a primit și nu ne-a scris niciodată pleacă cel mult o trimitere la 30 min. Fereastra ocupată →
       ofertele așteaptă și pleacă singure când omul scrie pe WhatsApp (green-api-webhook-agent.php). lib/king-aicall-ritm.php */
    if ($aiwa && $lin === $AI_LINE && $agent_nm === '' && (!function_exists('king_flag_get') || king_flag_get('aicall_wa_ritm_30', true))) {
        @require_once __DIR__ . '/../lib/king-aicall-ritm.php'; @require_once __DIR__ . '/../lib/king-aicall-profil.php';
        if (function_exists('king_aic_ritm_take') && !(function_exists('aic_is_fleet') && aic_is_fleet('40' . $p9)) && !king_aic_ritm_take($p9)) {
            king_aic_ritm_wait($p9, $ids, $pz);
            aip_fact(['k' => 'asteapta', 'ph' => $p9, 'ids' => $ids]);   // 21.12: continuitatea din /aicall/ (când a fost rugat să scrie)
            @file_put_contents(__DIR__ . '/../data/crm/aicall/_props.log', date('Y-m-d H:i:s') . ' | RITM_ASTEAPTA ' . substr($p9, 0, 3) . '***' . substr($p9, -3) . ' | ' . implode(',', $ids) . "\n", FILE_APPEND | LOCK_EX);
            aip_out(['ok' => false, 'asteapta_mesajul_omului' => true, 'nota' => 'NU am trimis încă. Spune-i omului, firesc: „Scrieți-mi un «Bună» pe WhatsApp, chiar pe numărul ăsta de pe care vorbim, și vă trimit ofertele pe loc.” Ofertele pleacă singure în clipa în care scrie. NU spune că le-ai trimis.']);
        }
    }
    $send_link = static function (string $p9, string $u) use ($aiwa): bool {
        if ($aiwa) { $inst = (string)$aiwa['wa_instance']; $host = function_exists('king_ga_host') ? king_ga_host($inst) : 'api.green-api.com';
            $ch = curl_init('https://' . $host . '/waInstance' . $inst . '/sendMessage/' . $aiwa['wa_token']);
            curl_setopt_array($ch, [CURLOPT_RETURNTRANSFER => true, CURLOPT_TIMEOUT => 15, CURLOPT_POST => true, CURLOPT_HTTPHEADER => ['Content-Type: application/json'],
                CURLOPT_POSTFIELDS => json_encode(['chatId' => '40' . $p9 . '@c.us', 'message' => $u], JSON_UNESCAPED_UNICODE)]);
            $ok = str_contains((string)curl_exec($ch), 'idMessage'); curl_close($ch); return $ok; }
        $GLOBALS['KING_SEND_KIND'] = 'aicall_link'; $ok = function_exists('site_send_wa') && site_send_wa('40' . $p9, $u, true, true); unset($GLOBALS['KING_SEND_KIND']); return $ok; };
    if ($lnk) { @require_once __DIR__ . '/../green-api-wa.php';
        foreach ($lnk as $u) { if ($send_link($p9, $u)) $lsent[] = $u; }
        @file_put_contents(__DIR__ . '/../data/crm/aicall/_props.log', date('Y-m-d H:i:s') . ' | LINK ' . substr($p9, 0, 3) . '***' . substr($p9, -3) . ' | ' . implode(' ', $lsent) . "\n", FILE_APPEND | LOCK_EX); }
    if ($pz) { $php = is_file('/opt/cpanel/ea-php84/root/usr/bin/php') ? '/opt/cpanel/ea-php84/root/usr/bin/php' : '/usr/local/bin/php';
        @exec('nohup ' . $php . ' -d date.timezone=Europe/Bucharest ' . escapeshellarg(dirname(__DIR__) . '/bin/aicall-trimite.php') . ' --ph=40' . $p9 . ' --poze=' . implode(',', $pz) . ($aiwa ? ' --linia=' . escapeshellarg($lin) : '') . ' > /dev/null 2>&1 &');
        foreach ($pz as $z) $lsent[] = 'pozele P' . $z; }
    if (!$ids) aip_out(['ok' => (bool)$lsent, 'linkuri_trimise' => $lsent, 'nota' => $lsent ? 'Trimis pe WhatsApp de pe numarul agentiei. Spune-i omului ca tocmai i l-ai trimis.' : 'Spune-mi codurile ofertelor (P + 6 cifre) sau linkul de pe ' . $SITE_HOST . '.']);
    $byId = []; foreach ((array)($data['properties'] ?? $data) as $p) $byId[(int)($p['id'] ?? 0)] = $p;
    $cntf = __DIR__ . '/../data/crm/aicall/_trimise_' . date('Ymd') . '.json'; $C = json_decode((string)@file_get_contents($cntf), true) ?: [];
    /* 18.12 aceeași cale ca butonul 🚀 —
       king_reco_send_do (lib/king-reco-send-core.php), rulată în fundal de bin/aicall-trimite.php ca AI-ul să nu aștepte; aici doar alegem */
    @require_once __DIR__ . '/../lib/king-client-proposals.php'; @require_once __DIR__ . '/../lib/king-reco-send-core.php';
    $sent = []; $skip = []; $ok_ids = []; $relink = []; $fleet_ids = [];
    foreach (array_slice($ids, 0, 3) as $id) {
        $p = $byId[$id] ?? null;
        if (!$p || ($p['status'] ?? '') !== 'activ') { $skip[] = 'P' . $id . ' (nu e disponibilă)'; continue; }
        /* 18.12 (proba: AI-ul a zis „l-am trimis”, iar trimiterea a fost refuzată „deja trimis pe 15.12”): aceeași verificare ca trimiterea însăși */
        @require_once __DIR__ . '/../lib/king-aicall-profil.php';
        if (function_exists('aic_is_fleet') && aic_is_fleet('40' . $p9)) { $fleet_ids[] = $id; $sent[] = 'P' . $id; continue; }   // 18.12 numerele noastre primesc mereu cardul întreg („forma corectă”)
        $prev = function_exists('king_proposal_sent_before') ? king_proposal_sent_before('40' . $p9, $id, true) : (function_exists('king_received_before') ? king_received_before('40' . $p9, $id, true) : null);
        if ($prev) {
            @require_once __DIR__ . '/../lib/king-aicall-profil.php';
            if (function_exists('aic_is_fleet') && aic_is_fleet('40' . $p9)) { $fleet_ids[] = $id; $sent[] = 'P' . $id; continue; }   // flota (proba): tot cardul întreg
            $skip[] = 'P' . $id . ' (a primit-o deja' . (!empty($prev['ts']) ? ' pe ' . date('d.m', (int)$prev['ts']) : '') . ' — e în conversația de WhatsApp; nu o retrimitem)'; continue; }
        if (function_exists('king_reco_stale_check') && ($st = king_reco_stale_check('40' . $p9, $id))) { $skip[] = 'P' . $id . ' (' . ($st['err'] ?? 'nu mai e disponibilă') . ')'; continue; }
        if ((int)($C[$p9] ?? 0) + count($ok_ids) >= ($reddit ? 3 : 10) || ($reddit && (int)($C['_reddit'] ?? 0) + count($ok_ids) >= 50)) { $skip[] = 'P' . $id . ' (limita zilei)'; continue; }
        $ok_ids[] = $id; $sent[] = 'P' . $id;
    }
    if (count($ids) > 3) $skip[] = 'peste 3 oferte — trimit doar primele 3';
    if (!empty($relink)) { @require_once __DIR__ . '/../green-api-wa.php';
        foreach (array_keys($lnk) as $u) if (strpos($u, $SITE_HOST . '/anunturi/') !== false && !in_array($u, $lsent, true)) { if ($send_link($p9, $u)) $lsent[] = $u; } }
    if ($ok_ids) {
        $C[$p9] = (int)($C[$p9] ?? 0) + count($ok_ids);
        if ($reddit) $C['_reddit'] = (int)($C['_reddit'] ?? 0) + count($ok_ids);
        $php = is_file('/opt/cpanel/ea-php84/root/usr/bin/php') ? '/opt/cpanel/ea-php84/root/usr/bin/php' : '/usr/local/bin/php';
        @exec('nohup ' . $php . ' -d date.timezone=Europe/Bucharest ' . escapeshellarg(dirname(__DIR__) . '/bin/aicall-trimite.php') . ' --ph=40' . $p9 . ' --ids=' . implode(',', $ok_ids) . ($aiwa ? ' --linia=' . escapeshellarg($lin) : '') . ' > /dev/null 2>&1 &');
    }
    if ($fleet_ids) { $php = is_file('/opt/cpanel/ea-php84/root/usr/bin/php') ? '/opt/cpanel/ea-php84/root/usr/bin/php' : '/usr/local/bin/php';
        @exec('nohup ' . $php . ' -d date.timezone=Europe/Bucharest ' . escapeshellarg(dirname(__DIR__) . '/bin/aicall-trimite.php') . ' --ph=40' . $p9 . ' --ids=' . implode(',', $fleet_ids) . ($aiwa ? ' --linia=' . escapeshellarg($lin) : '') . ' --flota > /dev/null 2>&1 &'); }
    @file_put_contents($cntf, json_encode($C), LOCK_EX);
    aip_fact(['k' => 'trimis', 'ph' => $p9, 'ids' => $ok_ids, 'sarite' => $skip]);
    @file_put_contents(__DIR__ . '/../data/crm/aicall/_props.log', date('Y-m-d H:i:s') . ' | TRIMITE ' . substr($p9, 0, 3) . '***' . substr($p9, -3) . ' | ' . implode(',', $sent) . ' | sarite: ' . implode('; ', $skip) . "\n", FILE_APPEND | LOCK_EX);
    aip_out(['ok' => (bool)($sent || $lsent), 'trimise' => $sent, 'linkuri_trimise' => $lsent, 'sarite' => $skip,
        'nota' => $sent ? 'Pleaca acum pe WhatsApp, ' . ($agent_nm !== '' ? 'de pe numarul agentului ' . $agent_nm : ($aiwa ? 'de pe numarul de pe care v-am sunat' : 'de pe numarul agentiei')) . ', cu poza si linkul. Spune-i omului: „V-am trimis chiar acum pe WhatsApp ' . (count($sent) > 1 ? 'ofertele' : 'oferta') . ($aiwa ? ', de pe numărul ăsta de pe care vă sun.”' : ', de pe numarul agentiei.”') . ($skip ? ' NU au plecat: ' . implode('; ', $skip) . ' — spune-i omului exact asta.' : '') : ($lsent ? 'Am trimis linkul pe WhatsApp: ' . implode(' ', $lsent) . '. Spune-i omului ca tocmai i l-ai trimis.' : 'NU am trimis nimic: ' . implode('; ', $skip) . ' — spune-i omului exact asta, NU spune ca ai trimis.')]);
}
$all = (array)($data['properties'] ?? $data);
/* 18.12
   {creier:1} → TOT ce trebuie să știe de la începutul apelului, ca text: toate anunțurile active (aceeași listă albă, fără etaj/proprietar)
   + llms-full.txt (King) + hartablocurilor.ro/llms.txt + evaluareonline.ro/llms.txt. Cache 5 min. Comutator aicall_creier. */
if (!empty($in['creier']) && (!function_exists('king_flag_get') || king_flag_get('aicall_creier', true))) {
    $cf = __DIR__ . '/../data/crm/aicall/_creier8.txt';
    if (is_file($cf) && time() - filemtime($cf) < 300) aip_out(['ok' => true, 'text' => (string)file_get_contents($cf)]);
    $L = []; $n = ['inchiriere' => 0, 'vanzare' => 0];
    $srt = array_values(array_filter($all, 'is_array')); usort($srt, static fn($x, $y) => strcmp((string)($y['date_listed'] ?? ''), (string)($x['date_listed'] ?? '')));
    foreach ($srt as $p) { if (($p['status'] ?? '') !== 'activ') continue; $o = $sigur($p, false);
        $t = $fold((string)($o['tranzactie'] ?? '')); if (isset($n[$t])) $n[$t]++;
        /* 18.12: rând SCURT — vocea ChatGPT acceptă max 16.384 tokeni de instrucțiuni (creierul de 46.000 de caractere nu pornea sesiunea) */
        $oras = (string)($o['oras'] ?? ''); $tipS = ['Apartament' => 'ap', 'Garsoniera' => 'garsonieră', 'Casa' => 'casă'][(string)($o['tip'] ?? '')] ?? mb_strtolower((string)($o['tip'] ?? ''));
        $L[] = ($o['cod'] ?? '') . ' ' . ($t === 'vanzare' ? 'VÂNZARE' : 'chirie') . ' ' . $tipS . (!empty($o['camere']) && $tipS !== 'garsonieră' ? ' ' . $o['camere'] . 'c' : '')
            . (!empty($o['suprafata_utila_mp']) ? ' ' . round($o['suprafata_utila_mp']) . 'mp' : '') . ', ' . (($oras !== '' && stripos($oras, 'bucuresti') === false) ? $oras . ' ' : '') . ($o['zona'] ?? '')
            . (!empty($o['strada_si_numar']) ? ' (' . $o['strada_si_numar'] . ')' : '') . (!empty($o['etaj']) ? ', etaj ' . preg_replace('/^etaj\s*/i', '', $o['etaj']) : '') . ', ' . str_replace([' / lună', ' / luna'], '/lună', (string)($o['pret_text'] ?? ''))
            . (!empty($o['pret_portaluri']) ? ' preț KING (portaluri ' . (int)$o['pret_portaluri'] . '€)' : '') . ', ' . (int)($o['poze'] ?? 0) . ' poze' . (!empty($o['video_youtube']) ? ', video' : '')
            . (!empty($o['adaugat']) ? ', adăugat ' . substr($o['adaugat'], 0, 5) . ' ' . substr($o['adaugat'], 11) : '')
            . (!empty($o['an_constructie']) ? ', bloc ' . $o['an_constructie'] : ''); }
    /* numărătorile gata făcute, ca vocea să le spună pe loc */
    $G = []; $TOT = [];
    foreach ($srt as $p) { if (($p['status'] ?? '') !== 'activ') continue; $o = $sigur($p, false);
        $t = $fold((string)($o['tranzactie'] ?? '')) === 'vanzare' ? 'vânzare' : 'chirie'; $tp = (string)($o['tip'] ?? '');
        $k = $t . ' ' . ($tp === 'Garsoniera' ? 'garsoniere' : (in_array($tp, ['Apartament', 'Penthouse', 'Duplex'], true) ? 'apartamente ' . (int)($o['camere'] ?? 0) . ' camere' : mb_strtolower($tp)));
        if ($tp === 'Garsoniera' || in_array($tp, ['Apartament', 'Penthouse', 'Duplex'], true)) { $kc = ($tp === 'Garsoniera' ? 'garsoniere' : (int)($o['camere'] ?? 0) . ' camere'); $TOT[$kc][$t] = ($TOT[$kc][$t] ?? 0) + 1; }   // 18.12: „câte de 3 camere?” = 22 ca pe site (chirie + vânzare + penthouse)
        $pr = (int)($o['pret'] ?? 0); $st = $t === 'chirie' ? 50 : 25000; $b = (int)(floor($pr / $st) * $st);
        $G[$k]['n'] = ($G[$k]['n'] ?? 0) + 1; $G[$k]['b'][$b] = ($G[$k]['b'][$b] ?? 0) + 1;
        $z = (string)($o['zona'] ?? ''); if ($z !== '') $G[$k]['z'][$z] = ($G[$k]['z'][$z] ?? 0) + 1; }
    ksort($G); $NUM = []; ksort($TOT);
    foreach ($TOT as $kc => $v) $NUM[] = 'TOTAL ' . $kc . ' (cum arată site-ul fără filtru de tranzacție): ' . array_sum($v) . ' = ' . implode(' + ', array_map(static fn($t, $c) => $c . ' ' . ($t === 'chirie' ? 'de închiriat' : 'de vânzare'), array_keys($v), $v));
    foreach ($G as $k => $g) { ksort($g['b']); arsort($g['z']);
        $NUM[] = $k . ': ' . $g['n']
            . ' — zone: ' . implode(', ', array_map(static fn($z, $c) => $z . ' ' . $c, array_slice(array_keys($g['z']), 0, 12), array_slice($g['z'], 0, 12)))
            . (count($g['z']) > 12 ? ' și încă ' . (count($g['z']) - 12) . ' zone (cauta_proprietati cu zona)' : ''); }
    $R = dirname(__DIR__);
    $md = static fn(string $t, int $n): string => mb_substr(trim((string)preg_replace(['/^#.*$/m', '/\|[-| ]+\|\n/', '/\*\*/', '/\n{2,}/'], ['', '', '', "\n"], $t)), 0, $n);
    /* 19.12 creierul are MĂRIME FIXĂ. Întâi ce nu crește cu numărul de anunțuri
       (numărătorile, King, Harta, evaluarea), apoi cele mai noi anunțuri cât încap în buget; restul vin prin cauta_proprietati. Înainte: lista întreagă era
       PRIMA și creierul ajunsese la 30.000 de caractere → OpenAI refuza sesiunea (16.384 tokeni) și pica orice apel pe vocea GPT. Buget: $max (caractere). */
    $head = "=== ANUNȚURILE KING ACTIVE ACUM: " . count($L) . " (" . $n['inchiriere'] . " de închiriat, " . $n['vanzare'] . " de vânzare), actualizat " . date('d.m.Y H:i') . " ===\n"
        . "\n=== CÂTE AVEM, PE CATEGORII ȘI ZONE (exact; pentru un INTERVAL DE PREȚ nu număra tu — cheamă cauta_proprietati cu pret_min/pret_max, „total” e cifra exactă) ===\n" . implode("\n", $NUM)
        . "\n\n=== KING IMOBILIARE (" . $SITE_HOST . ") — PRIORITATEA ===\n" . $md((string)@file_get_contents($R . '/llms-full.txt'), 7000)
        . "\n\n=== HARTA BLOCURILOR (hartablocurilor.ro), pe scurt ===\n" . $md((string)@file_get_contents($R . '/hartablocurilor.ro/llms.txt'), 1500)
        . "\n\n=== EVALUARE ONLINE (evaluareonline.ro), pe scurt ===\n" . $md((string)@file_get_contents($R . '/evaluareonline.ro/llms.txt'), 1000)
        . "\n\n=== CELE MAI NOI ANUNȚURI (cod, tranzacție, tip, camere (c), mp, zonă (stradă), preț, poze, video, data adăugării, anul blocului; toate în București dacă nu scrie altfel). "
        . "„preț KING” = prețul nostru, mai mic decât pe portaluri — îl spui pe ĂSTA și explici că pe portaluri apare mai mare. „video” = are tur video pe YouTube, îl poți trimite pe WhatsApp. ===\n";
    $max = 20000;
    $txt = $head; $k = 0;
    foreach ($L as $ln) { if (strlen($txt) + strlen($ln) + 1 > $max) break; $txt .= $ln . "\n"; $k++; }
    if ($k < count($L)) $txt .= "… încă " . (count($L) - $k) . " anunțuri mai vechi: pentru ele chemi cauta_proprietati (zonă, camere, preț, cod) — răspunsul vine într-o secundă.\n";
    @file_put_contents($cf, $txt, LOCK_EX);
    aip_out(['ok' => true, 'text' => $txt]);
}
$cod = strtoupper(trim((string)($in['cod'] ?? '')));
if ($cod === '' && preg_match('/\bP?\s?(1\d{5})\b/i', (string)($in['text'] ?? ''), $m)) $cod = 'P' . $m[1];
if ($cod !== '') {
    $id = preg_replace('/\D/', '', $cod);
    foreach ($all as $p) if ((string)($p['id'] ?? '') === $id && (aip_fact(['k' => 'gasit', 'ids' => [(int)$id]]) || true)) aip_out(['ok' => true, 'total' => 1, 'rezultate' => [$sigur($p, true)],
        'nota' => ($p['status'] ?? '') === 'activ' ? '' : 'Proprietatea nu mai este disponibila (inchiriata/vanduta sau retrasa).']);
    aip_out(['ok' => true, 'total' => 0, 'rezultate' => [], 'nota' => 'Nu exista o proprietate King cu acest cod.']);
}

$tr = $fold((string)($in['tranzactie'] ?? '')); $tip = $fold((string)($in['tip'] ?? ''));
$cam = (int)($in['camere'] ?? 0); $pmin = (int)($in['pret_min'] ?? 0); $pmax = (int)($in['pret_max'] ?? 0);
$zona = $fold((string)($in['zona'] ?? '')); $txt = $fold((string)($in['text'] ?? ''));
$inact = !empty($in['inactive']) && $in['inactive'] !== 'false';
/* 
   cuvintele astea înseamnă „caută în anunțurile retrase”, nu text de căutat → doar anunțurile care NU mai sunt active */
$only_inact = false;
if (preg_match('/\b(inactiv\w*|retras\w*|vandut\w*|inchiriat\w*|scos\w*|nu mai e activ\w*|vechi)\b/', $txt . ' ' . $zona)) {
    $inact = $only_inact = true; $txt = trim(preg_replace('/\s+/', ' ', preg_replace('/\b(inactiv\w*|retras\w*|vandut\w*|inchiriat\w*|scos\w*|nu mai e activ\w*|vechi|de curand|recent)\b/', '', $txt)));
    $zona = trim(preg_replace('/\b(inactiv\w*|retras\w*)\b/', '', $zona), " ,"); }
/* 18.12 toate filtrele de pe /proprietati/, aceleași reguli */
$f_metro = (int)($in['metrou_max_minute'] ?? 0);
$f_park = !empty($in['parcare']) && $in['parcare'] !== 'false';
$f_smin = (float)($in['suprafata_min'] ?? 0); $f_smax = (float)($in['suprafata_max'] ?? 0);
$f_amin = (int)($in['an_min'] ?? 0); $f_amax = (int)($in['an_max'] ?? 0);
$f_mob = $fold((string)($in['mobilat'] ?? '')); $f_bai = (int)($in['bai_min'] ?? 0);
$f_emin = (isset($in['etaj_min']) && is_numeric($in['etaj_min']) && (int)$in['etaj_min'] >= 0) ? (int)$in['etaj_min'] : null;   // -1 = nespus
$f_emax = (isset($in['etaj_max']) && is_numeric($in['etaj_max']) && (int)$in['etaj_max'] >= 0) ? (int)$in['etaj_max'] : null;
$f_cald = $fold((string)($in['incalzire'] ?? ''));
$f_pet = !empty($in['animale']) && $in['animale'] !== 'false';
$zonas = $zona === '' ? [] : array_values(array_filter(array_map('trim', preg_split('/\s*(?:,|;|\/|\bsi\b|\bsau\b)\s*/', $zona)), static fn($z) => mb_strlen($z) > 2));
if ($zona !== '' && !$zonas) $zonas = [$zona];
/* 19.12 satele comunei Chiajna — anunțurile scriu „Militari Residence” / „Rosu”, nu „Chiajna” */
if (in_array('chiajna', $zonas, true)) $zonas = array_values(array_unique(array_merge($zonas, ['militari residence', 'rosu', 'dudu'])));
/* sectorul = ca pe /proprietati/
   (pinul în poligonul sectorului, altfel zona → sector), nu text căutat în titlu. */
$sect = []; if (isset($in['sector']) && (int)$in['sector'] >= 1 && (int)$in['sector'] <= 6) $sect[(int)$in['sector']] = 1;   // 18.12: parametrul sector (rezerva ElevenLabs)
foreach (array_merge([$zona, $txt], $zonas) as $_z) if (preg_match_all('/\bsector(?:ul)?\s*([1-6])\b|\bs([1-6])\b/', $_z, $_m)) foreach (array_merge($_m[1], $_m[2]) as $_d) if ($_d !== '') $sect[(int)$_d] = 1;
$sect = array_keys($sect);
if ($sect) { $zonas = array_values(array_filter($zonas, static fn($z) => !preg_match('/\bsector(?:ul)?\s*[1-6]\b|^s[1-6]$/', $z)));
    $zona = implode(', ', $zonas); $txt = trim(preg_replace('/\bsector(?:ul)?\s*[1-6]\b/', '', $txt));
    @require_once __DIR__ . '/../lib/king-sector-colors.php'; }
$sector_of = static function (array $p): int {
    $g = function_exists('king_sector_from_point') ? (int)king_sector_from_point($p['lat'] ?? 0, $p['lng'] ?? 0) : 0;
    if ($g >= 1 && $g <= 6) return $g;
    $z = function_exists('prop_zona_sector') ? (int)prop_zona_sector(trim((string)($p['zona'] ?? ''))) : 0;
    return ($z >= 1 && $z <= 6) ? $z : 0; };
$res = []; $cand = [];
foreach ($all as $p) {
    if (!$inact && ($p['status'] ?? '') !== 'activ') continue;
    if ($only_inact && ($p['status'] ?? '') === 'activ') continue;
    $ptr = $fold((string)($p['tranzactie'] ?? ''));
    if ($tr !== '' && strpos($ptr, strpos($tr, 'vanz') !== false || strpos($tr, 'cumpar') !== false ? 'vanz' : 'inch') === false) continue;
    if ($tip !== '') { $pt = $fold((string)($p['tip'] ?? '') . ' ' . ($p['title'] ?? ''));
        $want = strpos($tip, 'garson') !== false ? 'garson' : (strpos($tip, 'cas') !== false || strpos($tip, 'vil') !== false ? 'cas' : (strpos($tip, 'teren') !== false ? 'teren' : (strpos($tip, 'spati') !== false || strpos($tip, 'comerc') !== false || strpos($tip, 'birou') !== false ? 'spati' : 'apart')));
        if (strpos($pt, $want) === false && !($want === 'cas' && strpos($pt, 'vil') !== false) && !($want === 'spati' && strpos($pt, 'birou') !== false)
            && !(strpos($want, 'apart') === 0 && preg_match('/penthouse|duplex|studio|garson/', $pt))) continue; }   // 18.12 audit: ca pe site, apartament ⊇ garsonieră (1 cameră ≤ 430: site 11, vocea 2)   // 18.12: penthouse-ul de 3 camere e tot apartament (site-ul arată 22, vocea zicea 20)
    if ($cam > 0 && (int)($p['camere'] ?? 0) !== $cam) continue;
    $pr = (int)($p['pret_raw'] ?? 0); if (function_exists('king_price_king_eff')) $pr = (int)king_price_king_eff((string)($p['id'] ?? ''), (float)$pr);   // 18.12: filtrul pe prețul KING, ca /proprietati/
    if ($pmin > 0 && $pr < $pmin) continue;
    if ($pmax > 0 && $pr > $pmax) continue;
    $hay = $fold(($p['title'] ?? '') . ' ' . ($p['zona'] ?? '') . ' ' . ($p['localitate'] ?? '') . ' ' . ($p['strada'] ?? '') . ' ' . ($p['vecinatati'] ?? '') . ' ' . ($p['near_by_text'] ?? ''));
    if ($sect && !in_array($sector_of($p), $sect, true)) continue;
    if ($f_park && ((int)($p['parcari'] ?? 0) + (int)($p['garaje'] ?? 0)) <= 0) continue;
    $xs = (float)($p['suprafata'] ?? 0); if (($f_smin && $xs < $f_smin) || ($f_smax && $xs > $f_smax)) continue;
    $xa = (int)($p['an_constructie'] ?? 0); if (($f_amin && !($xa > 0 && $xa >= $f_amin)) || ($f_amax && !($xa > 0 && $xa <= $f_amax))) continue;
    if ($f_mob !== '') { $xm = $fold((string)($p['mobilat'] ?? '')); $xm = in_array($xm, ['lux', 'modern'], true) ? 'complet' : $xm;
        if (strpos($f_mob, 'nemob') !== false || strpos($f_mob, 'fara') !== false) { if ($xm !== '' && strpos($xm, 'nemob') === false) continue; }
        elseif (strpos($xm, strpos($f_mob, 'partial') !== false ? 'partial' : (strpos($f_mob, 'complet') !== false || strpos($f_mob, 'mobilat') !== false ? 'complet' : $f_mob)) === false) continue; }
    if ($f_bai && (int)($p['bai'] ?? 0) < $f_bai) continue;
    if ($f_emin !== null || $f_emax !== null) { $xe = $p['etaj'] ?? null; if ($xe === null || $xe === '' || !is_numeric($xe)) continue;
        if (($f_emin !== null && (int)$xe < $f_emin) || ($f_emax !== null && (int)$xe > $f_emax)) continue; }
    if ($f_cald !== '' && strpos($fold((string)($p['incalzire'] ?? '') . ' ' . json_encode($p['dotari_utilitati'] ?? [], JSON_UNESCAPED_UNICODE) . ' ' . ($p['title'] ?? '')), strpos($f_cald, 'central') !== false ? 'central' : (strpos($f_cald, 'termof') !== false || strpos($f_cald, 'radet') !== false ? 'termof' : (strpos($f_cald, 'pomp') !== false ? 'pomp' : $f_cald))) === false) continue;
    if ($f_pet && empty($p['pet_friendly']) && strpos($fold((string)($p['descriere'] ?? '') . ' ' . ($p['title'] ?? '')), 'animal') === false) continue;
    if ($f_metro > 0) { $mm = $metro_of($p); if (!$mm || $mm['min'] > $f_metro) continue; }
    if ($zona !== '' && !array_filter($zonas, static fn($z) => strpos($hay, $z) !== false)) { $cand[] = $p; continue; }   // 18.12: mai multe zone („Mihai Bravu, Dristor”) + vecinii pe hartă
    if ($txt !== '') { $ok = true; foreach (array_filter(explode(' ', $txt), static fn($w) => mb_strlen($w) > 2 && !in_array($w, ['cam', 'camere', 'euro', 'eur', 'lei', 'din', 'zona', 'apartament', 'inchiriere', 'vanzare', 'pentru', 'langa'], true)) as $w)
        if (strpos($hay . ' ' . $fold((string)($p['descriere'] ?? '') . ' ' . json_encode([$p['dotari_dotari'] ?? '', $p['dotari_finisaje'] ?? '', $p['dotari_utilitati'] ?? '', $p['extras'] ?? '', $p['incalzire'] ?? '', $p['climatizare'] ?? '', $p['finisaje'] ?? '', $p['compartimentare'] ?? '', $p['tip_cladire'] ?? '', $p['ref'] ?? '', 'P' . ($p['id'] ?? '')], JSON_UNESCAPED_UNICODE)), $w) === false) { $ok = false; break; }
        if (!$ok) continue; }
    $res[] = $p;
}
usort($res, static fn($a, $b) => strcmp((string)($b['date_listed'] ?? ''), (string)($a['date_listed'] ?? '')));
/* și ce e APROAPE pe hartă (≤ 2,5 km de centrul
   anunțurilor noastre din zona cerută), cu aceleași filtre */
$aproape = [];
if ($zonas && $cand) {
    $cx = 0; $cy = 0; $cn = 0;
    foreach ($all as $p) { $hz = $fold(($p['title'] ?? '') . ' ' . ($p['zona'] ?? '') . ' ' . ($p['strada'] ?? ''));
        if ((float)($p['lat'] ?? 0) && array_filter($zonas, static fn($z) => strpos($hz, $z) !== false)) { $cx += (float)$p['lat']; $cy += (float)$p['lng']; $cn++; } }
    if ($cn) { $cx /= $cn; $cy /= $cn;
        foreach ($cand as $p) { if (!(float)($p['lat'] ?? 0)) continue;
            $km = 6371 * 2 * asin(sqrt(sin(deg2rad(((float)$p['lat'] - $cx) / 2)) ** 2 + cos(deg2rad($cx)) * cos(deg2rad((float)$p['lat'])) * sin(deg2rad(((float)$p['lng'] - $cy) / 2)) ** 2));
            if ($km <= 2.5) $aproape[] = [$km, $p]; }
        usort($aproape, static fn($a, $b) => $a[0] <=> $b[0]); $aproape = array_slice($aproape, 0, 4); } }
if ($only_inact) usort($res, static fn($a, $b) => strcmp((string)($b['date_modified'] ?? $b['date_listed'] ?? ''), (string)($a['date_modified'] ?? $a['date_listed'] ?? '')));   // 19.12: retrase = cele scoase cel mai recent întâi
$tot = count($res); $res = array_slice($res, 0, 6);
if ($res) aip_fact(['k' => 'gasit', 'ids' => array_map(static fn($p) => (int)($p['id'] ?? 0), $res)]);
@file_put_contents(__DIR__ . '/../data/crm/aicall/_props.log', date('Y-m-d H:i:s') . ' | ' . json_encode(array_diff_key($in, ['token' => 1]), JSON_UNESCAPED_UNICODE) . " | $tot\n", FILE_APPEND | LOCK_EX);
aip_out(['ok' => true, 'total' => $tot, 'rezultate' => array_map(static fn($p) => $sigur($p, $tot <= 2), $res),
    'aproape' => array_map(static fn($x) => ['la_km' => round($x[0], 1)] + $sigur($x[1], false), $aproape),
    'nota' => ($tot === 0 ? 'Nu am gasit proprietati King cu aceste criterii in zona ceruta.' : ($tot > 6 ? "Sunt $tot rezultate; am trimis cele mai noi 6. Cere criterii mai precise sau un cod." : ''))
        . (($sect && $tot > 0) ? ' Toate rezultatele SUNT in Sectorul ' . implode(' / ', $sect) . ' (cartierele lor fac parte din sector) — spune-i omului ca sunt in sector, nu „aproape”.' : '')   // 19.12 audit 846f21: „In S5 nu apare nimic, avem aproape Sebastian, Rahova”
        . ($aproape ? ' APROAPE (aceleasi criterii, la cel mult 2,5 km): ' . count($aproape) . ' — propune-le omului, spunand zona lor (ex. „in Vitan, la un kilometru de Mihai Bravu”).' : '')]);
