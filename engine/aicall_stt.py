#!/usr/bin/env python3
# 18.12 „vreau ca transcrierea sa fie mai corecta" — dupa apel, inregistrarea stereo (un canal = o voce) trece prin
# ElevenLabs Scribe (romana, fiecare canal separat); canalul asistentului se alege dupa potrivirea cu transcrierea live.
import json, os, re, subprocess
ENV = '/opt/smitline/.env'
def key():
    for l in open(ENV, encoding='utf-8', errors='ignore'):
        if l.startswith('ELEVENLABS_API_KEY='): return l.split('=', 1)[1].strip()
    return ''
def channels(mp3):
    p = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=channels', '-of', 'csv=p=0', mp3], capture_output=True, text=True)
    try: return int(p.stdout.strip().splitlines()[0])
    except Exception: return 0
def scribe(mp3, model):
    p = subprocess.run(['curl', '-s', '-m', '300', '-X', 'POST', 'https://api.elevenlabs.io/v1/speech-to-text', '-H', 'xi-api-key: ' + key(),
                        '-F', 'model_id=' + model, '-F', 'language_code=ron', '-F', 'use_multi_channel=true', '-F', 'tag_audio_events=false',
                        '-F', 'timestamps_granularity=word', '-F', 'file=@' + mp3], capture_output=True, text=True)
    return json.loads(p.stdout or '{}')
WRD = re.compile(r"[a-zăâîșțşţ]+", re.I)
def words(t): return set(w.lower() for w in WRD.findall(t or '') if len(w) > 2)
def transcribe(d):
    mp3 = os.path.join(d, 'rec.mp3')
    if not os.path.exists(mp3) or channels(mp3) != 2: return None
    r = {}
    for m in ('scribe_v2', 'scribe_v1'):
        r = scribe(mp3, m)
        if r.get('transcripts'): r['_model'] = m; break
    T = r.get('transcripts') or []
    if len(T) < 2: return {'eroare': str(r.get('detail') or r)[:300]}
    live = {'agent': '', 'om': ''}
    for l in open(os.path.join(d, 'events.jsonl'), encoding='utf-8'):
        e = json.loads(l)
        if e.get('type') == 'call.transcript':
            live['agent' if (e.get('data') or {}).get('speaker') == 'agent' else 'om'] += ' ' + (e['data'].get('text') or '')
    la, lo = words(live['agent']), words(live['om'])
    def score(t):
        w = words(t.get('text', '')); return len(w & la) - len(w & lo)
    ai_ch = max(T, key=score).get('channel_index', 0)
    seg = []
    for t in T:
        cine = 'ai' if t.get('channel_index', 0) == ai_ch else 'om'
        cur = None
        for w in t.get('words') or []:
            if w.get('type') != 'word': continue
            s = float(w.get('start') or 0); e = float(w.get('end') or s)
            if cur and s - cur['_e'] <= 1.2: cur['text'] += ' ' + w['text']; cur['_e'] = e
            else:
                cur = {'cine': cine, 't': round(s, 1), 'text': w['text'], '_e': e}; seg.append(cur)
    seg.sort(key=lambda x: x['t'])
    out = []
    for s in seg:   # replicile consecutive ale aceluiasi vorbitor se lipesc
        s.pop('_e', None); s['text'] = re.sub(r'\s+([,.?!;:])', r'\1', s['text']).strip()
        if out and out[-1]['cine'] == s['cine']: out[-1]['text'] += ' ' + s['text']
        else: out.append(s)
    return {'replici': out, 'model': r.get('_model'), 'canal_ai': ai_ch, 'v': 1}
if __name__ == '__main__':
    import sys; print(json.dumps(transcribe(sys.argv[1]), ensure_ascii=False, indent=1)[:2500])
