<?php
/*
 * REFERENCE EXAMPLE — not runnable on its own.
 * This endpoint is the website side of the voice tools. It depends on the site's own private libraries
 * (everything under ../lib/, ../green-api-wa.php, ../bin/aicall-trimite.php, the data/ files), which are NOT part
 * of this repository (lib/shared.php is required outright; most other calls are guarded with function_exists()).
 * To use it you must supply your own listing source, WhatsApp sender and job queue. Read it as the contract the engine expects:
 * request fields, the server-side whitelist of listing fields, the JSON it returns.
 * Configuration read from the environment: AICALL_SITE_BASE.
 */
/**
 * /aicall/kb.php — cunoștințele PUBLICE King Imobiliare pentru asistentul vocal (GPT-Live + ElevenLabs), ca unealtă în timpul apelului.
 * Asistentul are acces doar la cunoștințele PUBLICE ale agenției: nimic confidențial, nimic din
 * datele proprietarilor. Orice e pe site știe să explice, să identifice, să recomande și să trimită pe WhatsApp.
 * Surse = DOAR ce e deja public pe site: llms-full.txt, întrebările frecvente (faq.php), articolele de blog (blog/_articles.php).
 * POST {intrebare} → {ok, fragmente[], articole[{titlu,link,despre}]}. Autentificare și comutator ca props.php (aicall_props).
 */
date_default_timezone_set('Europe/Bucharest');
$SITE = rtrim((string)(getenv('AICALL_SITE_BASE') ?: ('https://' . ($_SERVER['HTTP_HOST'] ?? 'example.com'))), '/');   // public base URL of the site
header('Content-Type: application/json; charset=utf-8'); header('Cache-Control: no-store'); header('X-Robots-Tag: noindex, nofollow');
function aik_out($a, int $c = 200): void { http_response_code($c); echo json_encode($a, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES); exit; }
@require_once __DIR__ . '/../lib/king-flag.php';
if (function_exists('king_flag_get') && (!king_flag_get('aicall_props', true) || !king_flag_get('aicall_kb', true))) aik_out(['ok' => false, 'error' => 'oprit'], 503);
$key = trim((string)@file_get_contents(__DIR__ . '/../data/secrets/aicall_ingest.key'));
$hdr = (string)($_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '');
if ($hdr === '' && !empty($_SERVER['HTTP_X_AICALL_KEY'])) $hdr = 'Bearer ' . (string)$_SERVER['HTTP_X_AICALL_KEY'];
if ($key === '' || !hash_equals('Bearer ' . $key, $hdr)) aik_out(['ok' => false, 'error' => 'auth'], 401);

$in = json_decode((string)file_get_contents('php://input'), true); if (!is_array($in)) $in = [];
$in += $_GET; if (isset($in['parameters']) && is_array($in['parameters'])) $in = $in['parameters'] + $in;
$q = trim((string)($in['intrebare'] ?? $in['text'] ?? $in['q'] ?? ''));
if ($q === '') aik_out(['ok' => false, 'error' => 'Spune-mi ce vrei să afli.']);
$fold = static fn(string $s): string => mb_strtolower(strtr($s, ['ă'=>'a','â'=>'a','î'=>'i','ș'=>'s','ş'=>'s','ț'=>'t','ţ'=>'t','Ă'=>'a','Â'=>'a','Î'=>'i','Ș'=>'s','Ş'=>'s','Ț'=>'t','Ţ'=>'t']), 'UTF-8');
$STOP = array_flip(['si','sau','de','la','in','cu','pe','ce','cum','cat','cate','care','un','o','a','al','ale','este','e','sa','se','va','vreau','pentru','din','mai','imi','ma','nu','da','ati','aveti','voi','noi','dumneavoastra']);
$words = array_values(array_filter(preg_split('/[^a-z0-9]+/', $fold($q)) ?: [], static fn($w) => strlen($w) > 2 && !isset($STOP[$w])));
$score = static function (string $t) use ($words, $fold): int { $f = $fold($t); $s = 0; foreach ($words as $w) { $n = substr_count($f, $w); if (!$n && strlen($w) > 5) $n = substr_count($f, substr($w, 0, 5)); $s += min($n, 4) * (strlen($w) > 5 ? 2 : 1); } return $s; };

/* fragmente: secțiunile din llms-full.txt + perechile întrebare/răspuns din faq.php */
$chunks = [];
$llm = (string)@file_get_contents(__DIR__ . '/../llms-full.txt');
foreach (preg_split('/\n(?=#{2,3} )/', $llm) ?: [] as $sec) { $sec = trim($sec); if (strlen($sec) > 40) $chunks[] = mb_substr($sec, 0, 1400, 'UTF-8'); }
$faq = (string)@file_get_contents(__DIR__ . '/../faq.php');
if (preg_match_all("/'q'\s*=>\s*'((?:[^'\\\\]|\\\\.)*)',\s*'a'\s*=>\s*'((?:[^'\\\\]|\\\\.)*)'/s", $faq, $m, PREG_SET_ORDER))
    foreach ($m as $x) $chunks[] = 'Întrebare: ' . stripslashes($x[1]) . "\nRăspuns: " . stripslashes(strip_tags($x[2]));
$sc = []; foreach ($chunks as $i => $c) { $s = $score($c); if ($s > 0) $sc[$i] = $s; }
arsort($sc); $frag = []; foreach (array_slice(array_keys($sc), 0, 4) as $i) $frag[] = $chunks[$i];

/* articolele de blog (publice) — titlu, link, despre */
$arts = (array)(@include __DIR__ . '/../blog/_articles.php');
$as = []; foreach ($arts as $k => $a) if (is_array($a)) { $s = $score(($a['title'] ?? '') . ' ' . ($a['title'] ?? '') . ' ' . ($a['desc'] ?? '') . ' ' . ($a['kw'] ?? '')); if ($s > 0) $as[$k] = $s; }
arsort($as); $art = [];
foreach (array_slice(array_keys($as), 0, 3) as $k) $art[] = ['titlu' => (string)$arts[$k]['title'], 'link' => $SITE . (string)$arts[$k]['url'], 'despre' => (string)($arts[$k]['desc'] ?? '')];

@file_put_contents(__DIR__ . '/../data/crm/aicall/_props.log', date('Y-m-d H:i:s') . ' | KB ' . mb_substr($q, 0, 80, 'UTF-8') . ' | ' . count($frag) . ' fragm, ' . count($art) . " art\n", FILE_APPEND | LOCK_EX);
aik_out(['ok' => true, 'fragmente' => $frag, 'articole' => $art,
    'nota' => ($frag || $art) ? 'Raspunde pe scurt din aceste informatii publice, cu cuvintele tale. Un articol il poti trimite pe WhatsApp cu trimite_oferte_whatsapp (campul linkuri).' : 'Nu am gasit asta in informatiile publice King. Spune ca un coleg revine cu raspunsul.']);
