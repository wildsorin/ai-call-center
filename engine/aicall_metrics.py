# 17.12— Faza 0 a KING Voice Analytics.
# Din datele brute ale apelului (audio-trace.jsonl la Smitline, transcrierea la ElevenLabs) calculează metrici pe replici.
# Datele brute nu se schimbă; metricile au versiune și se pot recalcula oricând (METRICS_VERSION).
import json, os, re, statistics

METRICS_VERSION = 2   # 19.12: apelurile pe SIM (GSM fizic, Bluetooth) măsurate din înregistrarea stereo; fără date = fără scor
POFTIM = re.compile(r'\b(poftim|ce ai zis|ce a[țt]i zis|nu (te |v[ăa] )?(aud|[îi]n[țt]eleg)|nu se aude|alo+\?|repet[ăa]|mai spune)\b', re.I)
ROBOT = re.compile(r'\b(robot|ro-bot|e[șs]ti (un )?(om|real|ai|bot)|inteligen[țt][ăa] artificial|calculator|programat)\b', re.I)


def pct(v, p):
    if not v:
        return None
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


def _speech_segments(sends):
    """Intervalele în care vocea asistentului se aude la telefon: [început, sfârșit] din cadrele ne-silențioase."""
    seg = []
    for x in sends:
        if x.get('silent'):
            continue
        a = x['t'] + (x.get('ahead') or 0)
        b = a + 0.02
        if seg and a - seg[-1][1] < 0.25:
            seg[-1][1] = max(seg[-1][1], b)
        else:
            seg.append([a, b])
    return seg


def from_trace(path):
    L = [json.loads(l) for l in open(path) if l.strip()]
    sends = [x for x in L if x['kind'] == 'send']
    vs = [x['t'] for x in L if x['kind'] == 'vad_start']
    ve = [x['t'] for x in L if x['kind'] == 'vad_end']
    person = []   # replicile omului: [început, sfârșit]
    for a in vs:
        b = next((e for e in ve if e > a), None)
        if b:
            person.append([a, b])
    ai = _speech_segments(sends)
    m = {}
    first_in = next((x['t'] for x in L if x['kind'] == 'in'), 0.0)
    if ai:
        m['firstWordS'] = round(ai[0][0] - first_in, 2)     # de la primul sunet primit (≈ răspuns) până se aude asistentul
    oc = next((x['t'] for x in L if x['kind'] == 'opening_cue'), None)
    if ai and person and person[0][1] < ai[0][0]:
        m['afterHelloS'] = round(ai[0][0] - person[0][1], 2)  # de la sfârșitul lui „Alo” până se aude asistentul
    # latența pe replică: omul termină → asistentul începe să se audă (fără cazurile în care omul a vorbit din nou înainte)
    lat = []
    for i, (a, b) in enumerate(person):
        nxt = person[i + 1][0] if i + 1 < len(person) else 1e9
        s = next((seg for seg in ai if seg[0] > b), None)
        if s and s[0] < nxt:
            lat.append(round(s[0] - b, 3))
    m['turns'] = len(lat)
    m['latencyP50'] = pct(lat, 50)
    m['latencyP95'] = pct(lat, 95)
    m['latencyMax'] = max(lat) if lat else None
    m['latencies'] = lat
    # goluri în vorbire: cadru de vorbire trimis cu rezerva 0, după alt cadru de vorbire (sunetul s-a întrerupt)
    gaps, prev = 0, None
    for x in sends:
        if prev is not None and not prev.get('silent') and not x.get('silent') and (x.get('ahead') or 0) <= 0.001:
            gaps += 1
        prev = x
    m['speechGaps'] = gaps
    # vorbit peste: secundele în care se aud amândoi
    ov = 0.0
    for a, b in person:
        for s0, s1 in ai:
            ov += max(0.0, min(b, s1) - max(a, s0))
    m['overlapS'] = round(ov, 2)
    # oprire la întrerupere: omul începe să vorbească peste asistent → cât mai vorbește asistentul
    stops = []
    for a, b in person:
        s = next((seg for seg in ai if seg[0] < a < seg[1]), None)
        if s:
            stops.append(round(s[1] - a, 2))
    m['bargeIns'] = len(stops)
    m['stopAfterBargeInP50'] = pct(stops, 50)
    m['trimmed'] = sum(1 for x in L if x['kind'] == 'trim')
    return m


def from_transcript(events, t0=None):
    tr = [e for e in events if e.get('type') == 'call.transcript']
    om = ' '.join((e.get('data') or {}).get('text', '') for e in tr if (e.get('data') or {}).get('speaker') != 'agent')
    return {'poftim': len(POFTIM.findall(om)), 'robot': len(ROBOT.findall(om)),
            'wordsOther': len(om.split())}


def from_el_transcript(tr):
    """ElevenLabs: latența pe replică din time_in_call_secs (începutul replicii; mai grosier decât jurnalul audio)."""
    lat = []
    for i in range(1, len(tr)):
        a, b = tr[i - 1], tr[i]
        if a.get('role') == 'user' and b.get('role') == 'agent':
            m = (b.get('metrics') or {}).get('convai_llm_service_ttfb') or {}
            # fără durata replicii omului nu avem sfârșitul ei; ElevenLabs dă ttfb (LLM) + tts în metrics
            tt = (b.get('metrics') or {}).get('convai_tts_service_ttfb') or {}
            if m.get('elapsed_time') is not None:
                lat.append(round(float(m['elapsed_time']) + float(tt.get('elapsed_time') or 0), 3))
    return {'turns': len(lat), 'latencyP50': pct(lat, 50), 'latencyP95': pct(lat, 95), 'latencyMax': max(lat) if lat else None,
            'latencies': lat, 'latencySource': 'elevenlabs ttfb (LLM + voce), fără rețea'}


def _segs(a, ch, sr=8000, n=160, thr=500):
    seg, on, st = [], False, 0.0
    for i in range(0, len(a) // 2 - n, n):
        e = sum(abs(a[2 * (i + k) + ch]) for k in range(0, n, 4)) / (n / 4)
        if e > thr and not on: st, on = i / sr, True
        elif e <= thr and on: seg.append([st, i / sr]); on = False
    seg = [x for x in seg if x[1] - x[0] > 0.12]
    out = []
    for x in seg:   # replici: liniștile sub 0,6 s țin de aceeași replică
        if out and x[0] - out[-1][1] < 0.6: out[-1][1] = x[1]
        else: out.append(list(x))
    return [x for x in out if x[1] - x[0] > 0.2]


def from_stereo(path):
    """KING: apel pe SIM (puntea de pe PC) — stânga = omul, dreapta = asistentul (verificat pe call-aa440907 cu transcrierea)."""
    import array, subprocess
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '2', '-ar', '8000', '-f', 's16le', '-'], capture_output=True, timeout=120).stdout
    a = array.array('h', raw[:len(raw) - len(raw) % 4])
    H, A = _segs(a, 0), _segs(a, 1)
    m = {'latencySource': 'înregistrarea stereo a apelului (SIM), pe replici'}
    if A: m['firstWordS'] = round(A[0][0], 2)
    if H and A and H[0][0] < A[0][0]: m['afterHelloS'] = round(max(0.0, A[0][0] - H[0][1]), 2)
    lat = []
    for i, h in enumerate(H):
        nxt = H[i + 1][0] if i + 1 < len(H) else 1e9
        x = [s0 for s0, s1 in A if s0 >= h[1] - 0.05 and s0 < nxt]
        if x: lat.append(round(x[0] - h[1], 2))
    m.update({'turns': len(lat), 'latencies': lat, 'latencyP50': pct(lat, 50), 'latencyP95': pct(lat, 95), 'latencyMax': max(lat) if lat else None})
    ov = 0.0
    for h0, h1 in H:
        for a0, a1 in A: ov += max(0.0, min(h1, a1) - max(h0, a0))
    m['overlapS'] = round(ov, 2)
    stops = []
    for h0, h1 in H:   # omul intră peste asistent → cât mai vorbește asistentul
        for a0, a1 in A:
            if a0 < h0 < a1 - 0.2: stops.append(round(a1 - h0, 2))
    m['bargeIns'] = len(stops); m['stopAfterBargeInP50'] = pct(stops, 50)
    gaps = [round(A[i + 1][0] - A[i][1], 2) for i in range(len(A) - 1) if not any(A[i][1] <= h0 <= A[i + 1][0] for h0, _ in H) and A[i + 1][0] - A[i][1] > 1.2]
    m['speechGaps'] = len(gaps)
    return m


def score(m):
    """KING Voice Quality Score v0 — DOAR partea tehnică, necalibrată (ponderile se reglează după notele proprietarului)."""
    def lin(x, good, bad):
        if x is None:
            return None
        return max(0.0, min(100.0, 100 * (bad - x) / (bad - good)))
    parts = [(lin(m.get('latencyP50'), 0.8, 2.0), 0.35), (lin(m.get('latencyP95'), 1.2, 3.5), 0.15),
             (lin(m.get('afterHelloS') if m.get('afterHelloS') is not None else m.get('firstWordS'), 1.0, 3.5), 0.2),
             (lin(m.get('speechGaps'), 0, 10), 0.15), (lin(m.get('overlapS'), 0, 4), 0.1), (lin(m.get('poftim'), 0, 3), 0.05)]
    parts = [(v, w) for v, w in parts if v is not None]
    if not parts or (m.get('latencyP50') is None and m.get('firstWordS') is None and m.get('afterHelloS') is None):   # 19.12 doar „0 poftim” nu înseamnă 100/100
        return None
    return round(sum(v * w for v, w in parts) / sum(w for _, w in parts))


def _cj(d):
    try: return json.load(open(os.path.join(d, 'call.json')))
    except Exception: return {}


def compute(d, el_detail=None):
    m = {'version': METRICS_VERSION}
    tp = os.path.join(d, 'audio-trace.jsonl')
    if os.path.exists(tp):
        m.update(from_trace(tp)); m['source'] = 'smitline audio-trace (20 ms)'
    elif os.path.exists(os.path.join(d, 'rec.mp3')) and (_cj(d).get('recording') or {}).get('via') == 'sim':
        try: m.update(from_stereo(os.path.join(d, 'rec.mp3'))); m['source'] = 'stereo sim'
        except Exception as e: m['stereoError'] = str(e)[:120]
    elif el_detail is not None:
        m.update(from_el_transcript(el_detail.get('transcript') or [])); m['source'] = 'elevenlabs'
    ev = os.path.join(d, 'events.jsonl')
    if os.path.exists(ev):
        m.update(from_transcript([json.loads(l) for l in open(ev) if l.strip()]))
    m['scoreTech'] = score(m)
    return m
