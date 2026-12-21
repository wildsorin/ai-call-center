#!/usr/bin/env python3
# releu doar-ascultare pentru /aicall/.
# GET /listen/<callId>?exp=<unix>&sig=<hmac_sha256(cheie, callId|exp)>  →  NDJSON-ul daemonului (GET /v1/calls/{id}/listen), fără tokenul lui.
# Cheia = /opt/smitline/.aicall.key (aceeași cu AICALL_SITE_BASE/aicall/api.php, care semnează linkul pentru administrator, valabil 120 s).
import hashlib, hmac, http.client, os, re, threading, time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
KEY = open('/opt/smitline/.aicall.key').read().strip().encode()
# 18.12 apelurile primite (telefonul legat Bluetooth → ElevenLabs) nu trec prin daemon.
# Puntea de pe PC împinge aici sunetul ambelor părți (POST /listen/<cid>/push, NDJSON {side, audio} mulaw 8 kHz, cheia .el-inbound-key);
# GET /listen/<cid> pentru un apel din el-calls/ citește din acest hub, de la momentul conectării (live, fără reluare).
HUB = {}; HL = threading.Lock()
def hub(cid):
    with HL:
        h = HUB.get(cid)
        if h is None:
            h = HUB[cid] = {'cond': threading.Condition(), 'items': deque(maxlen=600), 'seq': 0, 'last': time.time(), 'end': False, 'n': 0}
            for k in [k for k, v in HUB.items() if time.time() - v['last'] > 600]: HUB.pop(k, None)
        return h
def inkey():
    try: return open('/opt/smitline/.el-inbound-key').read().strip()
    except OSError: return ''
# 18.12 GET /health — public, fără secrete, cache 30 s.
import json, base64 as _b64, subprocess, urllib.request
_HC = {'t': 0, 'd': None}
def _env():
    e = {}
    for ln in open('/opt/smitline/.env'):
        if '=' in ln and not ln.startswith('#'): k, v = ln.split('=', 1); e[k.strip()] = v.strip().strip('"')
    return e
ORIGIN = (os.environ.get('AICALL_SITE_BASE') or _env().get('AICALL_SITE_BASE', '')).rstrip('/')   # originea site-ului (CORS): doar schema + gazda
def _get(url, hdr, t=5):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=t) as r: return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as x: return x.code, {}
    except Exception: return 0, {}
def health():
    if _HC['d'] and time.time() - _HC['t'] < 30: return _HC['d']
    e = _env(); o = {'ts': int(time.time())}
    t0 = time.time(); st, _ = _get('http://127.0.0.1:8766/healthz', {}, 3)
    try: c = http.client.HTTPConnection('127.0.0.1', 8766, timeout=3); c.request('GET', '/healthz'); ok = c.getresponse().status == 200; c.close()
    except Exception: ok = False
    o['smitline'] = {'ok': ok and subprocess.run(['systemctl', 'is-active', '--quiet', 'smitline']).returncode == 0}
    o['sync'] = {'ok': subprocess.run(['systemctl', 'is-active', '--quiet', 'aicall-sync']).returncode == 0}
    sid, tok = e.get('TWILIO_ACCOUNT_SID', ''), e.get('TWILIO_AUTH_TOKEN', ''); au = {'Authorization': 'Basic ' + _b64.b64encode((sid + ':' + tok).encode()).decode()}
    s1, a = _get('https://api.twilio.com/2010-04-01/Accounts/%s.json' % sid, au); s2, b = _get('https://api.twilio.com/2010-04-01/Accounts/%s/Balance.json' % sid, au)
    o['twilio'] = {'ok': s1 == 200 and a.get('status') == 'active', 'stare': a.get('status', ''), 'sold': b.get('balance'), 'moneda': b.get('currency')}
    s3, u = _get('https://api.elevenlabs.io/v1/user/subscription', {'xi-api-key': e.get('ELEVENLABS_API_KEY', '')})
    rest = (u.get('character_limit') or 0) - (u.get('character_count') or 0) if s3 == 200 else None
    o['elevenlabs'] = {'ok': s3 == 200 and (rest or 0) > 0, 'credite': rest}
    s4, _ = _get('https://api.openai.com/v1/models/gpt-4o-mini', {'Authorization': 'Bearer ' + e.get('OPENAI_API_KEY', '')})
    o['openai'] = {'ok': s4 == 200}
    o['ms'] = int((time.time() - t0) * 1000); _HC.update(t=time.time(), d=o); return o

class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *a): pass
    def do_POST(self):
        m = re.fullmatch(r'/listen/(call-[a-f0-9]{8,40})/push', urlparse(self.path).path)
        n = int(self.headers.get('Content-Length') or 0); body = self.rfile.read(n) if n else b''
        k = inkey()
        if not m or not k or not hmac.compare_digest(k, self.headers.get('X-Inbound-Key', '')): return self.deny(403, 'nu')
        h = hub(m.group(1))
        with h['cond']:
            for ln in body.split(b'\n'):
                ln = ln.strip()
                if not ln: continue
                if ln.startswith(b'{"end"'): h['end'] = True; continue
                h['seq'] += 1; h['items'].append((h['seq'], ln))
            h['last'] = time.time(); h['cond'].notify_all()
        self.deny(200, str(h['n']))
    def hub_stream(self, cid):
        t0 = time.time()
        while cid not in HUB and time.time() - t0 < 8: time.sleep(0.3)
        if cid not in HUB: return self.deny(409, 'apelul nu trimite inca sunet')
        h = HUB[cid]
        if h['end']: return self.deny(409, 'apelul s-a incheiat')
        self.send_response(200); self.send_header('Content-Type', 'application/x-ndjson'); self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', ORIGIN); self.send_header('X-Accel-Buffering', 'no'); self.send_header('Transfer-Encoding', 'chunked'); self.end_headers()
        def w(b): self.wfile.write(b'%x\r\n%s\r\n' % (len(b), b)); self.wfile.flush()
        with h['cond']: h['n'] += 1; me = h['seq']
        try:
            w(b'{"format":{"encoding":"mulaw","rate":8000}}\n')
            while True:
                with h['cond']:
                    h['cond'].wait(1.0)
                    new = [ln for (q, ln) in h['items'] if q > me]; me = h['seq']; fin = h['end'] or time.time() - h['last'] > 25
                if new: w(b'\n'.join(new) + b'\n')
                if fin: break
            self.wfile.write(b'0\r\n\r\n')
        except (BrokenPipeError, ConnectionResetError): pass
        finally:
            with h['cond']: h['n'] -= 1
    def deny(self, code, msg):
        b = msg.encode(); self.send_response(code); self.send_header('Access-Control-Allow-Origin', ORIGIN)
        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if urlparse(self.path).path == '/listen/health':
            b = json.dumps(health()).encode(); self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Cache-Control', 'no-store')
            self.send_header('Access-Control-Allow-Origin', ORIGIN); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        u = urlparse(self.path); m = re.fullmatch(r'/listen/(call-[a-f0-9]{8,40})', u.path); q = parse_qs(u.query)
        if not m: return self.deny(404, 'nu')
        cid = m.group(1); exp = (q.get('exp') or [''])[0]; sig = (q.get('sig') or [''])[0]
        good = hmac.new(KEY, (cid + '|' + exp).encode(), hashlib.sha256).hexdigest()
        if not exp.isdigit() or int(exp) < time.time() or not hmac.compare_digest(good, sig): return self.deny(403, 'link expirat')
        if os.path.isdir('/opt/smitline/el-calls/' + cid): return self.hub_stream(cid)
        tok = open('/opt/smitline/.smitline/daemon.auth').read().strip()
        c = http.client.HTTPConnection('127.0.0.1', 8765, timeout=3600)
        c.request('GET', '/v1/calls/%s/listen' % cid, headers={'Authorization': 'Bearer ' + tok})
        r = c.getresponse()
        if r.status != 200: return self.deny(r.status, r.read().decode('utf-8', 'replace')[:300])
        self.send_response(200); self.send_header('Content-Type', 'application/x-ndjson'); self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', ORIGIN); self.send_header('X-Accel-Buffering', 'no'); self.send_header('Transfer-Encoding', 'chunked'); self.end_headers()
        try:
            while True:
                b = r.read1(65536) if hasattr(r, 'read1') else r.read(4096)
                if not b: break
                self.wfile.write(b'%x\r\n%s\r\n' % (len(b), b)); self.wfile.flush()
            self.wfile.write(b'0\r\n\r\n')
        except (BrokenPipeError, ConnectionResetError): pass
        finally: c.close()
ThreadingHTTPServer(('127.0.0.1', 8767), H).serve_forever()
