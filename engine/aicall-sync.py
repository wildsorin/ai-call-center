#!/usr/bin/env python3
# 17.12: trimite apelurile Smitline (call.json, events.jsonl, inregistrarea mp3) la site (AICALL_SITE_BASE + /aicall/api.php, op=ingest).
# Un apel se retrimite cand call.json se schimba (mtime); inregistrarea o data, dupa ce apelul s-a terminat.
import json, os, subprocess, sys, time, urllib.request
sys.path.insert(0, '/opt/smitline')
import el_calls   # 17.12: apelurile cu vocile ElevenLabs
import aicall_stt, threading   # 18.12: transcrierea din inregistrare (ElevenLabs Scribe, pe canale)
import aicall_metrics   # 17.12: metrici de calitate (latență pe replică, goluri, vorbit peste) — Faza 0 KING Voice Analytics
BASE = '/opt/smitline/.smitline/daemon-data/calls'
URL = el_calls.SITE + '/aicall/api.php?op=ingest&id=%s&kind=%s'
KEY = open('/opt/smitline/.aicall.key').read().strip()
STATE = '/opt/smitline/.aicall-sync.json'
st = json.load(open(STATE)) if os.path.exists(STATE) else {}
STT_DONE = set()
def stt_job(cid, d):
    try:
        r = aicall_stt.transcribe(d)
        if r and r.get("replici") and put(cid, "stt", json.dumps(r, ensure_ascii=False).encode()): STT_DONE.add(cid)
        elif r: print("stt", cid, str(r)[:200], flush=True)
    except Exception as e: print("stt", cid, e, flush=True)
def put(cid, kind, data):
    r = urllib.request.Request(URL % (cid, kind), data=data, method='POST', headers={'Authorization': 'Bearer ' + KEY, 'X-Aicall-Key': KEY, 'Content-Type': 'application/octet-stream', 'User-Agent': 'king-aicall-sync'})
    with urllib.request.urlopen(r, timeout=60) as x: return json.loads(x.read()).get('ok')
def get(op):
    r = urllib.request.Request(el_calls.SITE + '/aicall/api.php?op=' + op, headers={'Authorization': 'Bearer ' + KEY, 'X-Aicall-Key': KEY, 'User-Agent': 'king-aicall-sync'})
    with urllib.request.urlopen(r, timeout=20) as x: return json.loads(x.read())
def dial(j):   # 17.12: apel cerut din /aicall/ (vocea, scriptul, numarul alese in pagina)
    if str(j.get('voice', '')).startswith('el-') or j.get('from') == 'bt':   # KING: 'bt' = telefonul de la birou (Bluetooth), orice voce
        res = el_calls.bt_queue(j) if j.get('from') == 'bt' else el_calls.dial(j)
        r = urllib.request.Request(el_calls.SITE + '/aicall/api.php?op=jobdone&job=' + j['job'], data=json.dumps(res).encode(), method='POST', headers={'Authorization': 'Bearer ' + KEY, 'X-Aicall-Key': KEY, 'User-Agent': 'king-aicall-sync'})
        urllib.request.urlopen(r, timeout=20).read(); return
    # 17.12— varsta vocii = stilul de vorbire (timbrul GPT-Live e fix)
    age = {'marin': '22'}.get(j.get('voice'))
    persona = (('Esti o persoana de ' + age + ' de ani: vorbesti exact cum vorbeste in mod natural cineva de varsta asta in Romania (ritm, energie, intonatie, cuvinte).') if j.get('language', 'ro') == 'ro' else
               ('You are ' + age + ' years old: speak naturally, the way someone your age speaks (rhythm, energy, intonation, words).')) if age else ''   # 18.12 audit: apelurile in engleza
    # KING motorul deschide implicit cu numele proprietarului.
    _owner = bool(el_calls.OWNER_FIRST) and ('din partea lui ' + el_calls.OWNER_FIRST.lower()) in (str(j.get('objective') or '') + ' ' + str(j.get('detalii') or '')).lower()
    if not _owner:
        persona = (persona + '\n\n' if persona else '') + ('DESCHIDEREA: te prezinți ca „' + el_calls.ASSISTANT + ', asistentul AI de la ' + el_calls.BRAND + '”. NU spui „din partea lui ' + (el_calls.OWNER or 'proprietarului') + '” și nu pomenești numele vreunei persoane din agenție decât dacă omul întreabă cine e în spate.')
    ctx = '\n\n'.join(x for x in [persona, ('Persoana sunata: ' + j['who']) if j.get('who') else '', ('Scriptul complet:\n' + j['detalii']) if j.get('detalii') else ''] if x)
    cmd = ['node', 'packages/cli/src/smitline.mjs', 'call', '--to', j['to'], '--objective', j['objective'], '--voice', j['voice'], '--language', j.get('language', 'ro'), '--max-minutes', str(min(int(j.get('max', 5) or 5), 5))]   # 18.12 maxim 5 minute, pe toate căile
    # 19.12 KING: Twilio+GPT cadea cu invalid_value (instructiuni > 16384 tokeni) - context 24-32k caractere; ultimul reusit 18.12 15:15 (~4k).
    # Glumele intre prieteni (who/obiectiv cu "glum") NU primesc creierul King; restul: creierul taiat ca totalul sa ramana sub KING_CTX_MAX (implicit 18000 caractere).
    _gl = 'glum' in (str(j.get('who') or '') + ' ' + str(j.get('objective') or '')[:200]).lower()
    _hb = el_calls.history_block(j.get('to')); _bb = '' if _gl else el_calls.brain_block(j.get('language', 'ro'))
    _cm = int(el_calls.env().get('KING_CTX_MAX', '18000') or 18000); _room = _cm - len(ctx) - len(_hb)
    if len(_bb) > max(0, _room):
        _bb = (_bb[:_bb.rfind('\n', 0, _room)] + '\n... (lista continua: pentru anunturile care nu sunt aici chemi cauta_proprietati)') if _room > 2000 else ''
    if not _gl and 'LIMITA TA' not in _bb: _bb = el_calls.LIMITA + _bb   # 21.12 doar imobiliare/King, pe orice apel
    ctx = (ctx + _hb + _bb).strip()   # 18.12 creierul King + Harta Blocurilor + evaluare, de la început
    if ctx: cmd += ['--context', ctx]
    if not _owner: cmd += ['--on-behalf-of', el_calls.BRAND]
    # 17.12: „Sună de pe” ales în /aicall/ — Smitline citește .env la fiecare apel; SMITLINE_CALLER_ID are prioritate față de TWILIO_FROM_NUMBER
    fr = j.get('from') if (j.get('from') and j.get('from') in (el_calls.LINE_MAIN, el_calls.LINE_DEMO)) else el_calls.LINE_MAIN
    ln = [l for l in open('/opt/smitline/.env').read().splitlines() if not l.startswith('SMITLINE_CALLER_ID=')] + ['SMITLINE_CALLER_ID=' + fr]
    open('/opt/smitline/.env', 'w').write('\n'.join(ln) + '\n')   # pe loc: pastreaza drepturile 600
    env = dict(os.environ, PATH='/opt/node22/bin:' + os.environ.get('PATH', ''))
    p = subprocess.run(cmd, cwd='/opt/smitline', env=env, capture_output=True, text=True, timeout=90)
    out = {}
    try: out = json.loads(p.stdout[p.stdout.index('{'):])
    except Exception: pass
    res = {'id': out.get('id', '')} if out.get('id') else {'error': (p.stderr or p.stdout or 'eroare').strip()[-400:]}
    r = urllib.request.Request(el_calls.SITE + '/aicall/api.php?op=jobdone&job=' + j['job'], data=json.dumps(res).encode(), method='POST', headers={'Authorization': 'Bearer ' + KEY, 'X-Aicall-Key': KEY, 'User-Agent': 'king-aicall-sync'})
    urllib.request.urlopen(r, timeout=20).read()
while True:
    try:
        try: jobs = get('jobs').get('jobs', [])
        except Exception: jobs = []
        for j in jobs:
            if j.get('kind') == 'inchide':   # KING: butonul „Închide” din /aicall/
                try: print('inchide', j.get('id'), el_calls.hang(j.get('id')), flush=True)
                except Exception as e: print('inchide', e, flush=True)
                continue
            try: dial(j)
            except Exception as e: print('apel', e, flush=True)
        try: el_calls.poll()
        except Exception as e: print('el', e, flush=True)
        dirs = [os.path.join(BASE, x) for x in os.listdir(BASE)] + ([os.path.join(el_calls.BASE, x) for x in os.listdir(el_calls.BASE)] if os.path.isdir(el_calls.BASE) else [])
        for d in sorted(dirs):
            cid = os.path.basename(d); cj = os.path.join(d, 'call.json')
            if not cid.startswith('call-') or not os.path.exists(cj): continue
            ev = os.path.join(d, 'events.jsonl')
            m = os.path.getmtime(cj); me = os.path.getmtime(ev) if os.path.exists(ev) else 0; s = st.get(cid, {})
            if s.get('m') != m or s.get('e') != me:   # LIVE: events.jsonl creste in timpul apelului → trimis la fiecare schimbare
                ok = put(cid, 'call', open(cj, 'rb').read())
                if ok and me: ok = put(cid, 'events', open(ev, 'rb').read())
                if ok: s['m'] = m; s['e'] = me
            done = json.load(open(cj)).get('status') in ('completed', 'failed', 'canceled')
            wav = os.path.join(d, 'recording.wav'); mp3 = os.path.join(d, 'rec.mp3')
            if done and s.get('a') != 'sim' and os.path.exists(os.path.join(d, 'sim.wav')) and os.path.exists(mp3):   # KING: înregistrarea SIM (Bluetooth) bate mp3-ul ElevenLabs
                if put(cid, 'audio', open(mp3, 'rb').read()): s['a'] = 'sim'; s.pop('stt', None)
            elif done and not s.get('a') and os.path.exists(wav):
                subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', wav, '-ac', '2', '-b:a', '64k', mp3], check=True)
                if put(cid, 'audio', open(mp3, 'rb').read()): s['a'] = 1
            elif done and not s.get('a') and os.path.exists(mp3):   # ElevenLabs: inregistrarea vine direct mp3
                if put(cid, 'audio', open(mp3, 'rb').read()): s['a'] = 1
            if cid in STT_DONE: s['stt'] = 1
            if done and s.get('a') and not s.get('stt') and time.time() - s.get('sttt', 0) > 300 and os.path.exists(mp3):
                s['sttt'] = time.time()   # ffprobe o data la 5 min, nu la fiecare tur
                if aicall_stt.channels(mp3) == 2: threading.Thread(target=stt_job, args=(cid, d), daemon=True).start()
                else: s['stt'] = -1   # mono (ElevenLabs): pastreaza transcrierea ElevenLabs
            if done and s.get('q') != aicall_metrics.METRICS_VERSION and time.time() - s.get('qt', 0) > 300:   # metricile se calculează o dată per versiune (recalcul = METRICS_VERSION+1)
                try:
                    det = None
                    if not os.path.exists(os.path.join(d, 'audio-trace.jsonl')) and json.load(open(cj)).get('elConv'):
                        det = el_calls.el('GET', '/v1/convai/conversations/' + json.load(open(cj))['elConv'])
                    if put(cid, 'quality', json.dumps(aicall_metrics.compute(d, det)).encode()): s['q'] = aicall_metrics.METRICS_VERSION
                except Exception as e:
                    print('calitate', cid, e, flush=True); s['qt'] = time.time()   # reîncearcă peste 5 min
            st[cid] = s
        json.dump(st, open(STATE + '.tmp', 'w')); os.replace(STATE + '.tmp', STATE)
    except Exception as e:
        print('eroare', e, flush=True)
    time.sleep(2)
