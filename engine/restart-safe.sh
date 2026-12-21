#!/bin/bash
# 17.12: repornire Smitline DOAR cand niciun apel nu e in curs (o repornire la 21:25 a taiat un apel live).
cd /opt/smitline/.smitline/daemon-data/calls || exit 1
for i in $(seq 1 120); do
  n=$(python3 - <<'P'
import json, os, time
n = 0
for d in os.listdir('.'):
    f = d + '/call.json'
    if os.path.exists(f) and time.time() - os.path.getmtime(f) < 7200:
        try:
            if not json.load(open(f)).get('endedAt'): n += 1
        except Exception: pass
print(n)
P
)
  [ "$n" = "0" ] && { systemctl restart smitline; echo "repornit"; exit 0; }
  echo "astept: $n apel(uri) in curs"; sleep 10
done
echo "renunt: apel in curs de 20 min"; exit 1
