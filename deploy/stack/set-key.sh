#!/usr/bin/env bash
# Store the planner's Claude API key in this stack's .env and restart the app.
# Run it in the stack folder: sudo ./set-key.sh   (the key is not shown as you paste it)
set -euo pipefail
cd "$(dirname "$0")"
read -rsp "Paste the API key for the planner: " key; echo
key=$(printf '%s' "$key" | tr -d '[:space:]')
[[ $key == sk-ant-* ]] || { echo "That does not look like a Claude API key (sk-ant-...)." >&2; exit 1; }
if grep -q '^ANTHROPIC_API_KEY=' .env; then
  sed -i "s|^ANTHROPIC_API_KEY=.*|ANTHROPIC_API_KEY=$key|" .env
else
  printf 'ANTHROPIC_API_KEY=%s\n' "$key" >> .env
fi
chmod 600 .env
docker compose up -d saturday
echo "Saved. Settings shows the month's spend against the cap."
