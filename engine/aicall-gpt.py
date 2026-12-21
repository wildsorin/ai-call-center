"""KING: 
apelurile PRIMITE (puntea Bluetooth de pe PC, king_bridge.py) pe vocea GPT-Live a Andrei.

Puntea vorbește cu acest server EXACT ca la ElevenLabs (user_audio_chunk → audio / interruption / user_transcript / agent_response),
deci în punte se schimbă doar adresa. Aici: sesiunea GPT-Live (voce marin, mu-law 8 kHz), salutul, golul de răspuns umplut după 1 s
(„aha / da, da”, ca la apelurile ieșite), întreruperea când omul vorbește peste, transcrierea în dosarul apelului (/aicall/).
Port 127.0.0.1:8769, nginx location /gpt/. Oprire: KING_INBOUND_GPT=0 în .env (el_calls trimite iar totul la ElevenLabs)."""
import asyncio, audioop, base64, json, logging, os, random, sys, time

sys.path.insert(0, '/opt/smitline/meeting-runtime'); sys.path.insert(0, '/opt/smitline')
from aiohttp import web, WSMsgType
from voice_core import LiveSession, session_config, PCMU8, function_call_from
import phone_prompts as PP
from barge_in import SpeechDetector, frame_level_db
import el_calls

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('aicall-gpt')
SILENT_DB = -48.0
FR = 160   # 20 ms mu-law 8 kHz
CLIPS = '/opt/smitline/king-clips'


# KING 14 sunete scurte, nu 4, alese la întâmplare fără repetare apropiată
FILL_N = ('bc_aha', 'bc_dada', 'bc_mhm', 'bc_ok', 'fill2/mhm', 'fill2/aha', 'fill2/ihi', 'fill2/da', 'fill2/hm', 'fill2/bun', 'fill2/sigur', 'fill2/okei', 'fill2/ahada', 'fill2/aaa')
# KING la căutare, dacă modelul tace; vocea ei reală din apeluri
CHECK_N = ('real/osec_mauit', 'real/verific_imediat2', 'real/osecunda', 'real/mauit_imediat', 'fill2/unmoment', 'fill2/verific')


def _fillers(names=FILL_N):
    out = []; g = float(os.environ.get('KING_FILL_GAIN', '0.85'))
    for n in names:
        try:
            out.append(audioop.lin2ulaw(audioop.mul(audioop.ulaw2lin(open(os.path.join(CLIPS, n + '.ulaw'), 'rb').read(), 2), 2, g), 2))
        except OSError:
            pass
    return out


FILL = _fillers()
CHECK = _fillers(CHECK_N)


def _kb():   # KING tastarea reală, la nivelul simulării alese
    try:
        b = audioop.ulaw2lin(open(os.path.join(CLIPS, 'kb', 'tastare_moale.ulaw'), 'rb').read(), 2)
        return audioop.lin2ulaw(audioop.mul(b, 2, float(os.environ.get('KING_TYPE_GAIN', '0.15'))), 2)
    except OSError:
        return b''


KB = _kb()


def _pick(lst, recent):
    c = [i for i in range(len(lst)) if i not in recent] or list(range(len(lst)))
    i = random.choice(c); recent.append(i); del recent[:-min(4, len(lst) - 1)]
    return lst[i]


def _speech(b):
    try:
        return frame_level_db(b) >= SILENT_DB
    except Exception:
        return False


class Call:
    def __init__(self, ws, job):
        self.ws, self.job = ws, job
        self.d = el_calls.BASE + '/' + job['cid']
        self.det = SpeechDetector()
        self.ai_until = 0.0          # până când cântă telefonul ce i-am trimis
        self.drop = False            # omul a vorbit peste: aruncăm restul replicii modelului
        self.fill_at = 0.0; self.fill_i = 0; self.fill_recent = []; self.check_recent = []
        self.last_ai_speech = 0.0
        self.speech_until = 0.0; self.kb_pos = random.randrange(0, max(1, len(KB) - 8000)) if KB else 0; self.kb_end = 0.0; self.kb_seen = 0
        self.tr = {'agent': '', 'other': ''}; self.tr_at = {'agent': 0.0, 'other': 0.0}
        self.heard_other = False
        self.closed = False

    async def send(self, m):
        if not self.ws.closed:
            await self.ws.send_str(json.dumps(m))

    async def play(self, ulaw: bytes):
        now = time.monotonic()
        self.ai_until = max(self.ai_until, now) + len(ulaw) / 8000.0
        await self.send({'type': 'audio', 'audio_event': {'audio_base_64': base64.b64encode(ulaw).decode()}})

    async def flush_tr(self, who, force=False):
        t = self.tr[who].strip()
        if not t:
            return
        if not force and time.monotonic() - self.tr_at[who] < 1.2:
            return
        self.tr[who] = ''
        el_calls._event(self.d, 'call.transcript', {'speaker': who, 'text': t})
        # 18.12
        import re as _re
        lo = t.lower()
        if who == 'other' and _re.search(r'\b([îi]nchide|[îi]nchidem|[îi]nchizi|gata,? mersi|la revedere|pa,? pa|o zi bun[ăa]|o sear[ăa] bun[ăa])\b|^pa\b|\bpa$', lo):
            self.bye_at = time.monotonic()
            # 19.12 „închide” spus explicit = 2 s (cât zice „Pa”); restul (la revedere, pa) = 6 s
            asyncio.ensure_future(self._hang_later(2.0 if (_re.search(r"\b[îi]nchide\b", lo) and not _re.search(r"\bnu\s+[îi]nchide", lo)) else 6.0))
        if who == 'agent' and (getattr(self, 'bye_at', 0) or _re.search(r'\b[îi]nchid (acum|apelul|telefonul)\b', lo)) and _re.search(r'\b([îi]nchid|la revedere|o zi bun[ăa]|o sear[ăa] bun[ăa]|numai bine|pa)\b', lo):
            asyncio.ensure_future(self._hang_later(0.0))
        if who == 'other':
            await self.send({'type': 'user_transcript', 'user_transcript_event': {'user_transcript': t}})
        else:
            await self.send({'type': 'agent_response', 'agent_response_event': {'agent_response': t}})

    async def _hang_later(self, wait):
        await asyncio.sleep(wait)
        await asyncio.sleep(max(0.0, self.ai_until - time.monotonic()) + 0.8)   # lasă salutul să se audă până la capăt
        if not self.closed:
            log.info('închid la cererea omului / după salutul de final')
            self.end_evt.set()

    async def from_phone(self, live):
        async for msg in self.ws:
            if msg.type != WSMsgType.TEXT:
                if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
                continue
            try:
                m = json.loads(msg.data)
            except ValueError:
                continue
            if 'user_audio_chunk' not in m:
                continue
            u = base64.b64decode(m['user_audio_chunk'])
            if not getattr(self, 't_audio', 0): self.t_audio = time.monotonic()   # KING: tăcerea se numără de la răspuns, nu din timpul cât sună
            await live.send_audio(m['user_audio_chunk'])
            now = time.monotonic()
            for i in range(0, len(u) - FR + 1, FR):
                ch = self.det.feed(u[i:i + FR], playing=now < self.ai_until)
                if ch == 'start':
                    self.fill_at = 0.0
                    if now < self.speech_until:   # vorbește peste Andra (nu peste tastare): după 0,7 s tot vorbind → oprim ce mai cântă telefonul
                        asyncio.get_event_loop().call_later(float(os.environ.get('KING_YIELD_TAIL', '1.0')), lambda: asyncio.ensure_future(self.maybe_yield()))
                elif ch == 'end' and self.det.last_speech_ms >= 300:
                    self.fill_at = now + float(os.environ.get('KING_FILL_AFTER', '1.0'))

    async def maybe_yield(self):
        if self.det.speaking and time.monotonic() < self.ai_until:
            # KING dacă mai are puțin de spus, termină fraza
            if self.ai_until - time.monotonic() <= float(os.environ.get('KING_YIELD_FINISH', '1.2')):
                self.drop = True; return
            self.ai_until = 0.0; self.drop = True
            await self.send({'type': 'interruption', 'interruption_event': {}})

    async def from_live(self, live):
        async for ev in live.events():
            k = ev.get('type')
            if not hasattr(self, '_seen'):   # KING cronometru: prima aparitie a fiecarui tip de eveniment
                self._seen, self._seen_t0 = set(), time.time()
            if k not in self._seen and len(self._seen) < 14:
                self._seen.add(k); log.info('apel %s: +%.2f s %s', self.job.get('cid'), time.time() - self._seen_t0, k)
            if k == 'session.output_audio.delta':
                b = base64.b64decode(ev.get('delta') or '')
                if not b:
                    continue
                if not _speech(b):
                    self.drop = False   # modelul a tăcut: replica următoare trece
                    continue
                if self.drop:
                    continue
                self.fill_at = 0.0; self.last_ai_speech = time.monotonic()
                await self.play(b); self.speech_until = self.ai_until
            elif k in ('session.input_transcript.delta', 'session.output_transcript.delta'):
                who = 'other' if 'input' in k else 'agent'; other = 'agent' if who == 'other' else 'other'
                d = ev.get('delta') or ''
                if d.strip():
                    await self.flush_tr(other, force=True)
                    if who == 'other' and any(ch.isalpha() for ch in d):   # 18.12 audit: „...” nu e cuvânt
                        self.heard_other = True
                self.tr[who] += d; self.tr_at[who] = time.monotonic()
                if who == 'agent':   # KING: tastarea doar când spune că verifică / caută / notează
                    import re as _re
                    if len(self.tr['agent']) < self.kb_seen: self.kb_seen = 0
                    if _re.search(r'\b(verific|caut|m[ăa] uit|notez|am notat|not[ăa]m|scriu)\b', self.tr['agent'].lower()[self.kb_seen:]):
                        self.kb_seen = len(self.tr['agent']); self.type_for(2.5)
            elif k == 'response.event':
                call = function_call_from(ev)
                if call and call['name'] in ('cauta_proprietati', 'info_king_imobiliare', 'trimite_oferte_whatsapp', 'suna_inapoi', 'noteaza'):
                    asyncio.ensure_future(self.king_tool(live, call))
                elif call and call['name'] == 'end_call':
                    await asyncio.sleep(2.5)   # lasă salutul de la final să se audă
                    break
            elif k == 'session.closed':
                break

    def type_for(self, sec):
        if not KB or os.environ.get('KING_TYPE', '1') != '1':
            return
        new = self.kb_end <= time.monotonic(); self.kb_end = time.monotonic() + sec
        if new:
            asyncio.ensure_future(self._typing())

    async def _typing(self):   # bucăți de 0,4 s, doar cât tace și Andra, și omul
        n = 3200
        while not self.closed and time.monotonic() < self.kb_end:
            now = time.monotonic()
            if self.det.speaking or now < self.speech_until - 0.05:
                await asyncio.sleep(max(0.05, min(0.3, self.speech_until - now))); continue
            if self.kb_pos + n > len(KB): self.kb_pos = 0
            await self.play(KB[self.kb_pos:self.kb_pos + n]); self.kb_pos += n
            await asyncio.sleep(0.33)

    async def king_tool(self, live, call):
        if call['name'] == 'noteaza':   # KING notițele operatorului (call.note în /aicall/), cu tastare
            txt = str((call.get('arguments') or {}).get('text') or '').strip()[:400]
            if txt:
                el_calls._event(self.d, 'call.note', {'text': txt}); self.type_for(2.8)
            await live.submit_function_output(call['call_id'], json.dumps({'ok': True, 'notat': bool(txt)}))
            return
        if CHECK and not self.det.speaking and time.monotonic() >= self.ai_until and time.monotonic() - getattr(self, 'last_ai_speech', 0) > 1.2:
            self.fill_at = 0.0; await self.play(_pick(CHECK, self.check_recent))
        url = el_calls.SITE + '/aicall/kb.php' if call['name'] == 'info_king_imobiliare' else el_calls.SITE + '/aicall/props.php'
        def fetch():
            import urllib.request
            key = open('/opt/smitline/.aicall-props.key').read().strip()
            args = {k: v for k, v in (call['arguments'] or {}).items() if v not in ('', 0, None)}
            if call['name'] == 'trimite_oferte_whatsapp':
                args.update(trimite=1, telefon=self.job.get('caller') or '')
            if call['name'] == 'suna_inapoi':
                args.update(suna_inapoi=1, telefon=self.job.get('caller') or '', linie='bt', voce='marin', peste_sec=int((call['arguments'] or {}).get('peste_sec') or 0))
            req = urllib.request.Request(url, data=json.dumps(args).encode(), method='POST', headers={'X-Aicall-Key': key, 'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=12) as r:
                return r.read().decode('utf-8', 'replace')
        typing = call['name'] not in ('trimite_oferte_whatsapp', 'suna_inapoi')   # KING: tastează cât caută
        if typing:
            self.type_for(20)
        try:
            out = await asyncio.to_thread(fetch)
        except Exception as e:
            out = json.dumps({'ok': False, 'error': 'Cautarea nu a mers acum: ' + str(e)[:80]})
        if typing:
            self.kb_end = time.monotonic()
        el_calls._event(self.d, 'call.king_props', {'tool': call['name'], 'args': call.get('arguments')})
        await live.submit_function_output(call['call_id'], out)

    async def ticker(self):
        t0 = time.monotonic()
        while not self.closed:
            await asyncio.sleep(0.05)
            now = time.monotonic()
            # 18.12 omul n-a spus nimic în 20 s de la răspuns → închidem (nu stăm 5 minute)
            t0 = getattr(self, 't_audio', 0) or now
            if not self.heard_other and now - t0 >= float(os.environ.get('KING_NOSPEECH_END', '25') or 0) > 0:
                el_calls._event(self.d, 'call.no_speech_hangup', {'seconds': int(now - t0)})
                return
            if self.fill_at and now >= self.fill_at:
                self.fill_at = 0.0
                if FILL and not self.det.speaking and now >= self.ai_until:
                    await self.play(_pick(FILL, self.fill_recent)); self.fill_i += 1
            for w in ('agent', 'other'):
                await self.flush_tr(w)

    async def run(self):
        key = el_calls.env().get('OPENAI_API_KEY') or os.environ.get('OPENAI_API_KEY', '')
        # 18.12 aceleași unelte ca pe Twilio — anunțurile King + informații despre agenție
        lang = 'English' if self.job.get('language') == 'en' else 'Romanian'
        deleg = {'type': 'responses', 'responses': {'model': PP.DEFAULT_BACKEND_MODEL, 'tool_choice': 'auto', 'reasoning': {'effort': 'none'},   # 18.12— biroul nu mai gândește, doar caută
                 'instructions': ('Answer ONLY what was asked, in one short sentence: for „how many” give just the number; never list or describe listings unless asked. ' 'You are the back office of a King Imobiliare phone call. The voice already holds ALL active listings and everything about King, '
                                  'Harta Blocurilor and evaluareonline.ro, and answers from memory. For any count with a price range or several filters (how many 2-room flats between 450 and 500 euro) call cauta_proprietati and give its total EXACTLY; also call it for details not in that data '
                                  '(full description, amenities, surroundings of one listing); info_king_imobiliare only for deeper guides. Answer only from what the tools return, briefly, in ' + lang + '. '
                                  'If they ask to be called back later, call suna_inapoi with the delay in seconds from now. Call end_call only after the goodbye. ' + PP.NOTE_BACKEND),
                 'tools': [PP.KING_PROPS_TOOL, PP.KING_KB_TOOL, PP.KING_SEND_TOOL, PP.KING_CALLBACK_TOOL, PP.KING_NOTE_TOOL, PP.END_CALL_TOOL]}}
        _pr = self.job['prompt']
        if PP.NOTE_VOICE and 'glum' not in (str(self.job.get('who') or '') + ' ' + str(self.job.get('objective') or '')[:200]).lower():
            _pr += '\n\n' + PP.NOTE_VOICE   # KING: notițele + bunele practici și pe telefonul de la birou
        cfg = session_config(instructions=_pr, audio_format=PCMU8, voice='marin', delegation=deleg)
        # KING a doua încercare pe GPT înainte de rezervă
        live_cm = None
        _t0 = time.time()   # KING: cronometru — unde se duc secundele pana la salut (audit „sa vorbeasca instant”)
        for _att in range(2):
            live_cm = LiveSession(key, cfg); live = await live_cm.__aenter__()
            log.info('apel %s: legat la model in %.2f s (instructiuni %d caractere)', self.job.get('cid'), time.time() - _t0, len(_pr))
            ev_task = asyncio.create_task(self.from_live(live))
            try:
                await asyncio.wait_for(live.started.wait(), 6 if _att == 0 else 8)
                log.info('apel %s: sesiune pornita la %.2f s', self.job.get('cid'), time.time() - _t0)
                break
            except asyncio.TimeoutError:
                ev_task.cancel()
                try:
                    await live_cm.__aexit__(None, None, None)
                except Exception:
                    pass
                log.warning("apel %s: GPT nu a pornit (încercarea %d)", self.cid if hasattr(self, "cid") else "?", _att + 1)
                if _att:
                    raise
        try:
            await live.append('session.commentary.append',
                              (('The call just connected: WE called this person and they just answered. In ' + ('English' if self.job.get('language') == 'en' else 'Romanian') + ', ' + ('say only, relaxed: "' + self.job['first'] + '" ' if self.job.get('first') else 'greet them briefly and say who you are, in one short sentence. ')) if self.job.get('dir') == 'out' else ('The call just connected. The person CALLED US BACK. In ' + ('English' if self.job.get('language') == 'en' else 'Romanian') + ', say only, relaxed: "' + self.job['first'] + '" ')) +
                              # KING interdicția rămâne doar când salutul NU spune deja că e asistent AI (campania Hărții)
                              ('' if 'asistentul AI' in str(self.job.get('first') or '') else 'Say that you are an AI assistant. ') + 'Do NOT say you call on behalf of anyone. Then stop and wait for them to answer.')
            self.end_evt = asyncio.Event()
            # KING audit („de ce e mai lent la apelurile primite”): modelul începe să vorbească abia când CURGE sunet pe intrare. Cât sună telefonul
            # puntea nu trimite nimic → salutul ieșea după ~4,8 s (măsurat) în loc de ~1,1 s. Trimitem liniște până vine primul sunet real de pe linie.
            async def _prime():
                _sil = base64.b64encode(bytes([255]) * 160).decode('ascii')
                _t = time.monotonic()
                while not getattr(self, 't_audio', 0) and not self.closed and time.monotonic() - _t < 40:
                    await live.send_audio(_sil); await asyncio.sleep(0.02)
            if os.environ.get('KING_PRIME_SILENCE', '1') == '1':
                asyncio.create_task(_prime())
            tasks = [ev_task, asyncio.create_task(self.from_phone(live)), asyncio.create_task(self.ticker()), asyncio.create_task(self.end_evt.wait())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            self.closed = True
            for t in tasks:
                t.cancel()
            try:
                await live.close()
            except Exception:
                pass
        finally:
            try:
                await live_cm.__aexit__(None, None, None)
            except Exception:
                pass
        for w in ('agent', 'other'):
            if self.tr[w].strip():
                el_calls._event(self.d, 'call.transcript', {'speaker': w, 'text': self.tr[w].strip()})
        try:
            with el_calls.Lock(self.d):
                c = json.load(open(self.d + '/call.json'))
                c['result'] = {'outcome': 'partial' if self.heard_other else 'not_reached',
                               'summary': (('Apel dat de pe linia AI' if self.job.get('dir') == 'out' else 'Apel primit') + ', vocea Andrei (GPT-Live).') if self.heard_other else ('Am sunat; omul n-a spus nimic, am închis după 25 s.' if self.job.get('dir') == 'out' else 'Apel primit; omul n-a spus nimic.')}
                c['updatedAt'] = el_calls.now_iso(); el_calls._save(self.d, c)
        except Exception as e:
            log.warning('rezultat: %s', e)


async def ws_handler(req):
    tok = req.query.get('k', '')
    p = el_calls.JOBS + '/' + tok + '.json'
    if not tok.isalnum() or not os.path.exists(p):
        return web.Response(status=404)
    job = json.load(open(p))
    if job.get('kind') != 'gpt-inbound' or time.time() - job.get('created', 0) > 600:
        return web.Response(status=404)
    ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024, heartbeat=20)
    await ws.prepare(req)
    log.info('apel primit pe GPT: %s', job['cid'])
    try:
        await Call(ws, job).run()
    except Exception as e:
        log.exception('apel %s: %s', job['cid'], e)
    finally:
        await ws.close()
        try:
            os.remove(p)
        except OSError:
            pass
    return ws


app = web.Application()
app.router.add_get('/gpt/ws', ws_handler)
if __name__ == '__main__':
    web.run_app(app, host='127.0.0.1', port=8769, access_log=None)
