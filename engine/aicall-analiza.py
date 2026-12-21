#!/usr/bin/env python3
"""KING analiza pe canale a apelurilor Andrei.
Înregistrarea stereo (Twilio dual / Smitline): un canal = omul, celălalt = Andra. Pe fiecare apel: cine vorbește primul, după cât
vorbește Andra după „Alo”, golurile de răspuns (om → Andra și Andra → om), suprapunerile (vorbesc amândoi), cât vorbește fiecare, cine tace la final.
Rulare: aicall-analiza.py [YYYY-MM-DD] [--camp]  → tabel + mediane; JSON în <dosar>/analiza.json."""
import sys, os, glob, json, subprocess, array, statistics as S
ROOT = '/opt/smitline'; FR = 0.05; TH = 600
def pcm(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '2', '-ar', '8000', '-f', 's16le', '-'], capture_output=True).stdout
    a = array.array('h', raw); return a
def segs(a, ch, n):
    fr = int(8000 * FR); S_ = []; on = None; q = 0
    for i in range(0, n - fr, fr):
        s = a[(i * 2 + ch):((i + fr) * 2):2]; v = (sum(x * x for x in s) / len(s)) ** .5; k = i // fr
        if v > TH:
            if on is None: on = k
            q = 0
        elif on is not None:
            q += 1
            if q >= 8: S_.append((on * FR, (k - q + 1) * FR)); on = None; q = 0
    if on is not None: S_.append((on * FR, n / 8000))
    return [(round(x, 2), round(y, 2)) for x, y in S_ if y - x >= 0.15]
def analiza(path, ai_ch=None):
    a = pcm(path); n = len(a) // 2
    if n < 8000: return None
    A, B = segs(a, 0, n), segs(a, 1, n)
    if ai_ch is None:   # Twilio dual: ordinea canalelor nu e sigură → Andra = canalul care vorbește mai mult (în toate apelurile de până acum Andra vorbește de 2–7x mai mult)
        ai_ch = 1 if sum(y - x for x, y in B) >= sum(y - x for x, y in A) else 0
    AI, OM = (B, A) if ai_ch == 1 else (A, B)
    tot = lambda L: round(sum(y - x for x, y in L), 1)
    ev = sorted([(x, y, 'om') for x, y in OM] + [(x, y, 'ai') for x, y in AI])
    om_ai, ai_om, over = [], [], 0.0
    for x, y in OM:
        for p, q in AI: over += max(0, min(y, q) - max(x, p))
    for i in range(1, len(ev)):
        p, c = ev[i - 1], ev[i]
        if p[2] != c[2] and c[0] >= p[1] - 0.2:
            g = round(c[0] - p[1], 2)
            if 0 <= g < 10: (om_ai if c[2] == 'ai' else ai_om).append(g)
    first_om = OM[0][0] if OM else None; first_ai = AI[0][0] if AI else None
    return {'durata': round(n / 8000, 1), 'primul': (ev[0][2] if ev else ''), 'om_primul_cuvant': first_om, 'andra_prima': first_ai,
            'andra_dupa_alo': round(first_ai - OM[0][1], 2) if (OM and AI and first_ai >= OM[0][0]) else None,
            'gol_om_andra_med': round(S.median(om_ai), 2) if om_ai else None, 'gol_om_andra_max': max(om_ai) if om_ai else None,
            'gol_andra_om_med': round(S.median(ai_om), 2) if ai_om else None, 'replici_om': len(OM), 'replici_andra': len(AI),
            'vorbeste_om_s': tot(OM), 'vorbeste_andra_s': tot(AI), 'suprapus_s': round(over, 1), 'ultimul': (ev[-1][2] if ev else ''),
            'goluri_peste_2s': sum(1 for g in om_ai if g > 2)}
def main():
    day = next((x for x in sys.argv[1:] if x[:2] == '20'), None); rows = []
    for d in sorted(glob.glob(ROOT + '/el-calls/call-*') + glob.glob(ROOT + '/.smitline/daemon-data/calls/call-*'), key=os.path.getmtime):
        try: c = json.load(open(d + '/call.json'))
        except Exception: continue
        if day and not str(c.get('createdAt', '')).startswith(day): continue
        if c.get('direction') != 'outbound': continue
        p = d + '/rec.mp3' if os.path.exists(d + '/rec.mp3') and (c.get('recording') or {}).get('channels') == 2 else (d + '/recording.wav' if os.path.exists(d + '/recording.wav') else '')
        if not p: continue
        r = analiza(p, None if p.endswith('rec.mp3') else 1)
        if not r: continue
        r['id'] = os.path.basename(d); r['voce'] = (c.get('brief') or {}).get('voice'); r['ora'] = str(c.get('createdAt', ''))[11:16]
        json.dump(r, open(d + '/analiza.json', 'w'), ensure_ascii=False); rows.append(r)
    if '--json' in sys.argv: print(json.dumps(rows, ensure_ascii=False)); return
    for r in rows: print(r['ora'], r['voce'], r['id'][-6:], 'dur', r['durata'], '| primul', r['primul'], '| Andra după Alo', r['andra_dupa_alo'], '| gol om→Andra med', r['gol_om_andra_med'], 'max', r['gol_om_andra_max'], '| suprapus', r['suprapus_s'], '| vorbește om/Andra', r['vorbeste_om_s'], '/', r['vorbeste_andra_s'], '| ultimul', r['ultimul'])
    v = [r['andra_dupa_alo'] for r in rows if r['andra_dupa_alo'] is not None]
    print('MEDIANE: Andra după Alo', S.median(v) if v else None, '| n', len(rows))
main()
