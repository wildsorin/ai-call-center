# 18.12 uneltele ElevenLabs = copia uneltelor GPT din phone_prompts.py
import json, urllib.request, sys, os
sys.path.insert(0, "/opt/smitline/meeting-runtime"); import phone_prompts as PP
env = dict(l.split("=", 1) for l in open("/opt/smitline/.env").read().splitlines() if "=" in l)
K = env["ELEVENLABS_API_KEY"].strip(); A = open("/opt/smitline/.el-agent").read().strip(); PK = open("/opt/smitline/.aicall-props.key").read().strip()
SITE = (env.get("AICALL_SITE_BASE") or "").strip().rstrip("/") or sys.exit("AICALL_SITE_BASE lipseste din .env")
def call(m, u, body=None):
    r = urllib.request.Request("https://api.elevenlabs.io" + u, data=json.dumps(body).encode() if body is not None else None, method=m, headers={"xi-api-key": K, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=40) as x: return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:900]
def props_of(t):
    out = {}
    for k, v in t["parameters"]["properties"].items():
        ty = v["type"] if isinstance(v["type"], str) else [x for x in v["type"] if x != "null"][0]
        out[k] = {"type": ty, "description": v.get("description", k)[:900]}
    return out
SPEC = {
  "cauta_proprietati":       (PP.KING_PROPS_TOOL, SITE + "/aicall/props.php", {}),
  "info_king_imobiliare":    (PP.KING_KB_TOOL, SITE + "/aicall/kb.php", {}),
  "trimite_oferte_whatsapp": (PP.KING_SEND_TOOL, SITE + "/aicall/props.php", {"trimite": {"type": "integer", "constant_value": 1}, "telefon": {"type": "string", "dynamic_variable": "client_phone"}}),
  "suna_inapoi":             (PP.KING_CALLBACK_TOOL, SITE + "/aicall/props.php", {"suna_inapoi": {"type": "integer", "constant_value": 1}, "telefon": {"type": "string", "dynamic_variable": "client_phone"}, "linie": {"type": "string", "constant_value": "bt"}, "voce": {"type": "string", "constant_value": "marin"}}),
}
idsf = "/opt/smitline/.el-tools.json"; ids = json.load(open(idsf)) if os.path.exists(idsf) else {}
if "cauta_proprietati" not in ids: ids["cauta_proprietati"] = open("/opt/smitline/.el-tool-props").read().strip()
for name, (t, url, extra) in SPEC.items():
    pr = props_of(t); pr.update(extra)
    cfg = {"type": "webhook", "name": name, "description": t["description"][:1000], "response_timeout_secs": 15,
           "api_schema": {"url": url, "method": "POST", "request_headers": {"X-Aicall-Key": PK},
                          "request_body_schema": {"type": "object", "description": "Argumentele uneltei", "properties": pr, "required": [k for k in t["parameters"].get("required", []) if k in pr and k not in ("linkuri", "de_la_agent", "motiv") and not k.startswith(("metrou", "parcare", "suprafata", "an_", "mobilat", "bai", "etaj", "incalzire", "animale"))]}}}
    if ids.get(name):
        s, r = call("PATCH", "/v1/convai/tools/" + ids[name], {"tool_config": cfg})
    else:
        s, r = call("POST", "/v1/convai/tools", {"tool_config": cfg})
        if s == 200: ids[name] = r["id"]
    print(name, s, "" if s == 200 else str(r)[:500])
json.dump(ids, open(idsf, "w"))
s, a = call("GET", "/v1/convai/agents/" + A); pr = a["conversation_config"]["agent"]["prompt"]
ex = pr.get("tool_ids") or []; new = list(dict.fromkeys(ex + list(ids.values())))
s3, r3 = call("PATCH", "/v1/convai/agents/" + A, {"conversation_config": {"agent": {"prompt": {"tool_ids": new}}}})
print("agent", s3, "tools:", len(new), "builtin:", list((pr.get("built_in_tools") or {}).keys()), [k for k, v in (pr.get("built_in_tools") or {}).items() if v])
