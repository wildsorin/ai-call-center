#!/usr/bin/env python3
# 17.12: Twilio -> /el/twiml (instrucțiunile apelului, de la ElevenLabs) și /el/status (stările apelului). 127.0.0.1:8768, prin nginx.
import sys, traceback, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, '/opt/smitline')
import el_calls

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
        n = int(self.headers.get('Content-Length') or 0)
        form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
        tok = q.get('k', '')
        try:
            if u.path == '/el/twiml':
                x = el_calls.twiml(tok, form)
                if x is None: return self.out(404, b'')
                return self.out(200, x, 'application/xml')
            if u.path.startswith('/el/inbound/'):   # 18.12: apeluri primite prin telefonul legat Bluetooth (puntea de pe PC)
                if not el_calls.inbound_ok(self.headers.get('X-Inbound-Key', '')): return self.out(401, b'')
                import json as _j
                act = u.path.rsplit('/', 1)[-1]
                if act == 'start': return self.out(200, _j.dumps(el_calls.inbound_start(form), ensure_ascii=False).encode(), 'application/json')
                if act == 'conv': return self.out(200 if el_calls.inbound_conv(form) else 404, b'')
                if act == 'end': return self.out(200 if el_calls.inbound_end(form) else 404, b'')
                if act == 'outnext': return self.out(200, _j.dumps(el_calls.bt_next(form), ensure_ascii=False).encode(), 'application/json')   # KING: apeluri date prin Bluetooth
                if act == 'rec': return self.out(200 if el_calls.bt_rec(form) else 404, b'')   # KING: înregistrarea apelurilor prin SIM
                if act == 'missed': return self.out(200 if el_calls.reddit_missed(form) else 404, b'')   # KING: pierdute pe Digi (Reddit) → sunat înapoi
                if act == 'outstate': return self.out(200 if el_calls.bt_state(form) else 404, b'')
                return self.out(404, b'')
            if u.path == '/el/rec':   # KING: înregistrarea B/C
                return self.out(204 if el_calls.rec_done(q.get('c', ''), form) else 404, b'')
            if u.path == '/el/amd':   # KING: mesageria vocala (Twilio AMD asincron)
                el_calls.amd(tok, form); return self.out(204, b'')
            if u.path == '/el/status':
                el_calls.status(tok, form); return self.out(204, b'')
        except Exception:
            traceback.print_exc(); sys.stderr.flush()
            if u.path == '/el/twiml':   # Twilio citește un mesaj, nu tace
                return self.out(200, '<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ro-RO">Ne pare rău, a apărut o eroare tehnică.</Say><Hangup/></Response>'.encode(), 'application/xml')
            return self.out(500, b'')
        self.out(404, b'')
    def do_GET(self):   # KING: clipurile testului A/B (Twilio <Play>)
        import os, re
        m = re.match(r'^/el/clip/([a-z0-9_]+\.wav)$', urllib.parse.urlparse(self.path).path)
        f = '/opt/smitline/king-clips/' + m.group(1) if m else ''
        if not f or not os.path.exists(f): return self.out(404, b'')
        return self.out(200, open(f, 'rb').read(), 'audio/wav')
    def out(self, code, body, ct='text/plain'):
        self.send_response(code); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, f, *a): print(self.address_string(), f % a, flush=True)

ThreadingHTTPServer(('127.0.0.1', 8768), H).serve_forever()
