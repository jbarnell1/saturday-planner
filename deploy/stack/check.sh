#!/bin/sh
# Passes when the app answers inside the stack and has an idea bank.
cd "$(dirname "$0")" &&
docker compose exec -T saturday python -c "
import json, urllib.request
d = json.load(urllib.request.urlopen('http://127.0.0.1:8060/healthz', timeout=5))
raise SystemExit(0 if d['ok'] and d['ideas'] > 0 else 1)" </dev/null
