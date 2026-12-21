# o mostră scurtă în română pentru fiecare voce GPT-Live, o singură dată.
import asyncio, base64, os, subprocess, sys, time, wave
sys.path.insert(0, '/opt/smitline/meeting-runtime')
from voice_core import LiveSession, session_config, PCM24
KEY = [l.split('=', 1)[1].strip() for l in open('/opt/smitline/.env') if l.startswith('OPENAI_API_KEY=')][0]
OUT = '/opt/smitline/voice-samples'; os.makedirs(OUT, exist_ok=True)
TXT = 'Bună ziua! Sunt asistentul virtual al King Imobiliare. Vă sun în legătură cu apartamentul care v-a interesat. Aveți un minut să vorbim?'
async def one(v, age=None):
    cfg = session_config(instructions=('Ești o persoană de ' + age + ' de ani: vorbești exact cum vorbește în mod natural cineva de vârsta asta în România (ritm, energie, intonație, cuvinte). ' if age else '') + 'Vorbești doar în limba română, natural, ca la telefon. Când primești un text de spus, îl spui exact, o singură dată, apoi taci.', audio_format=PCM24, voice=v)
    pcm = bytearray(); last = None
    async with LiveSession(KEY, cfg) as s:
        async def rd():
            nonlocal last
            async for e in s.events():
                if e.get('type') == 'session.output_audio.delta':
                    b = base64.b64decode(e.get('delta') or ''); pcm.extend(b)
                    if any(abs(int.from_bytes(b[i:i+2], 'little', signed=True)) > 600 for i in range(0, len(b) - 1, 64)): last = time.time()
        t = asyncio.create_task(rd())
        await asyncio.wait_for(s.started.wait(), 20)
        async def mic():   # liniște 20 ms la 24 kHz, în timp real — GPT-Live merge pe ceasul intrării audio
            z = bytes(960)
            while True: await s.send_audio(z); await asyncio.sleep(0.02)
        m = asyncio.create_task(mic())
        await s.append('session.commentary.append', 'Spune exact, cu vocea ta, acest text: „' + TXT + '”')
        t0 = time.time()
        while time.time() - t0 < 25:
            await asyncio.sleep(0.3)
            if last and time.time() - last > 1.6: break
        t.cancel(); m.cancel()
    wv = f'{OUT}/{v}' + ('-' + age if age else '') + '.wav'
    with wave.open(wv, 'wb') as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(pcm))
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', wv, '-af', 'silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse', '-b:a', '64k', wv[:-4] + '.mp3'], check=True)
    print(v, round(len(pcm) / 48000, 1), 's', flush=True)
if sys.argv[1:2] == ['--age']:
    for a in sys.argv[3:]: asyncio.run(one(sys.argv[2], a))
    sys.exit()
for v in (sys.argv[1:] or ['cinder', 'vesper', 'stone', 'meridian', 'beacon', 'marin', 'quartz', 'willow', 'gleam', 'delta']):
    try: asyncio.run(one(v))
    except Exception as e: print(v, 'EROARE', repr(e)[:200], flush=True)
