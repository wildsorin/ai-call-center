# 17.12: mostrele vocilor ElevenLabs din /aicall/ (acelasi model ca la apel: eleven_flash_v2_5)
import json, urllib.request, sys, os
env = dict(l.split('=', 1) for l in open('/opt/smitline/.env').read().splitlines() if '=' in l)
K = env['ELEVENLABS_API_KEY'].strip()
V = {'owner': env.get('AICALL_OWNER_VOICE_ID', '').strip(), 'serban': '8nBBDfYxYXmDNaqTCxPH', 'robert': 'b4bnZ9y3ZRH0myLzE2B5',
     'mirela': 'neZC2DQ42NvDV1SyoMxN', 'anamaria': 'urzoE6aZYmSRdFQ6215h', 'anca': 'GRHbHyXbUO8nF4YexVTa'}
T = 'Bună ziua! Vă sun de la King Imobiliare, în legătură cu apartamentul pe care l-ați văzut. Aveți un minut să vorbim?'
os.makedirs('/opt/smitline/voice-samples/el', exist_ok=True)
for n, v in V.items():
    if not v or (len(sys.argv) > 1 and n not in sys.argv[1:]): continue
    b = json.dumps({'text': T, 'model_id': 'eleven_flash_v2_5', 'language_code': 'ro'}).encode()
    r = urllib.request.Request('https://api.elevenlabs.io/v1/text-to-speech/%s?output_format=mp3_44100_64' % v, data=b, method='POST', headers={'xi-api-key': K, 'Content-Type': 'application/json'})
    try:
        d = urllib.request.urlopen(r, timeout=60).read(); open('/opt/smitline/voice-samples/el/el-%s.mp3' % n, 'wb').write(d); print(n, len(d))
    except urllib.error.HTTPError as e: print(n, e.code, e.read()[:200])
