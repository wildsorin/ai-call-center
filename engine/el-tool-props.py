# 18.12: unealta „cauta_proprietati" a agentului ElevenLabs -> AICALL_SITE_BASE + /aicall/props.php (lista alba pe server)
import json, urllib.request, sys
env = dict(l.split("=", 1) for l in open("/opt/smitline/.env").read().splitlines() if "=" in l)
K = env["ELEVENLABS_API_KEY"].strip(); A = open("/opt/smitline/.el-agent").read().strip()
PK = open("/opt/smitline/.aicall-props.key").read().strip()
SITE = (env.get("AICALL_SITE_BASE") or "").strip().rstrip("/") or sys.exit("AICALL_SITE_BASE lipseste din .env")
def call(m, u, body=None):
    r = urllib.request.Request("https://api.elevenlabs.io" + u, data=json.dumps(body).encode() if body is not None else None, method=m, headers={"xi-api-key": K, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=40) as x: return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:900]
S = lambda t, d: {"type": t, "description": d}
tool = {"tool_config": {"type": "webhook", "name": "cauta_proprietati",
  "description": "Cauta in proprietatile King Imobiliare (cele de pe " + SITE.split("://")[-1] + "). Foloseste-o ORI DE CATE ORI omul intreaba de o proprietate, un cod (ex. P107154), un pret, un numar de camere, o zona sau ce oferte avem. Raspunde DOAR din ce intoarce unealta; nu inventa.",
  "response_timeout_secs": 15,
  "api_schema": {"url": SITE + "/aicall/props.php", "method": "POST",
    "request_headers": {"X-Aicall-Key": PK},
    "request_body_schema": {"type": "object", "description": "Criteriile cautarii; trimite doar ce a spus omul.", "properties": {
      "cod": S("string", "Codul proprietatii daca e spus, ex. P107154 (litera P + 6 cifre)."),
      "tranzactie": S("string", "inchiriere sau vanzare"),
      "tip": S("string", "apartament, garsoniera, casa, teren, spatiu comercial, birou"),
      "camere": S("integer", "Numarul de camere"),
      "pret_min": S("integer", "Pret minim in euro"),
      "pret_max": S("integer", "Pret maxim in euro (bugetul)"),
      "zona": S("string", "Zona sau cartierul, ex. Titan, Gara de Nord, Pipera"),
      "text": S("string", "Alte cuvinte cheie spuse de om (ex. terasa, parcare, metrou)")},
      "required": []}}}}
ids = [l for l in sys.argv[1:]]
s, r = call("POST", "/v1/convai/tools", tool); print("tool", s, r if s != 200 else r.get("id"))
if s == 200:
    tid = r["id"]; open("/opt/smitline/.el-tool-props", "w").write(tid)
    s2, a = call("GET", "/v1/convai/agents/" + A); ex = a["conversation_config"]["agent"]["prompt"].get("tool_ids") or []
    s3, r3 = call("PATCH", "/v1/convai/agents/" + A, {"conversation_config": {"agent": {"prompt": {"tool_ids": ex + [tid]}}}})
    print("agent", s3, r3 if s3 != 200 else r3["conversation_config"]["agent"]["prompt"].get("tool_ids"))
