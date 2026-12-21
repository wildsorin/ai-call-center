# 17.12: agentul ElevenLabs pentru /aicall/ (o singura data); vocea, scriptul si limba vin la fiecare apel (overrides)
import json, urllib.request, sys
env = dict(l.split('=', 1) for l in open('/opt/smitline/.env').read().splitlines() if '=' in l)
K = env['ELEVENLABS_API_KEY'].strip()
def call(m, u, body=None):
    r = urllib.request.Request('https://api.elevenlabs.io' + u, data=json.dumps(body).encode() if body is not None else None, method=m, headers={'xi-api-key': K, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(r, timeout=40) as x: return x.status, json.loads(x.read() or b'{}')
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:600]
llm = sys.argv[1] if len(sys.argv) > 1 else 'gpt-4o-mini'
body = {'name': 'KING Apeluri AI', 'tags': ['king', 'aicall'],
  'conversation_config': {
    'agent': {'language': 'ro', 'first_message': '', 'prompt': {'prompt': 'Esti asistentul AI al King Imobiliare. Vorbesti romaneste, scurt si natural.', 'llm': llm}},
    'tts': {'model_id': 'eleven_flash_v2_5', 'voice_id': '8nBBDfYxYXmDNaqTCxPH', 'agent_output_audio_format': 'ulaw_8000'},
    'asr': {'user_input_audio_format': 'ulaw_8000'}},
  'platform_settings': {'overrides': {'conversation_config_override': {
    'agent': {'first_message': True, 'language': True, 'prompt': {'prompt': True}}, 'tts': {'voice_id': True}}}}}
s, r = call('POST', '/v1/convai/agents/create', body)
print(s, r if s != 200 else {'agent_id': r.get('agent_id')})
if s == 200:
    open('/opt/smitline/.el-agent', 'w').write(r['agent_id'])
