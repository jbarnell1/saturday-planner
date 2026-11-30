#!/usr/bin/env bash
# Store a key in this stack's .env and restart the app. The key is not shown as you paste it.
#   sudo ./set-key.sh          the planner's Claude API key
#   sudo ./set-key.sh maps     a Google Maps Platform key with "Places API (New)" enabled
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-claude}" in
  claude) name=ANTHROPIC_API_KEY; label="Claude API key"; prefix="sk-ant-" ;;
  maps)   name=GOOGLE_MAPS_API_KEY; label="Google Maps key"; prefix="" ;;
  *) echo "Usage: $0 [claude|maps]" >&2; exit 2 ;;
esac
read -rsp "Paste the $label: " key; echo
key=$(printf '%s' "$key" | tr -d '[:space:]')
[[ ${#key} -ge 30 && $key == "$prefix"* ]] || { echo "That does not look like a $label." >&2; exit 1; }
if grep -q "^$name=" .env; then
  sed -i "s|^$name=.*|$name=$key|" .env
else
  printf '%s=%s\n' "$name" "$key" >> .env
fi
chmod 600 .env
docker compose up -d saturday
echo "Saved. Settings shows this month's use."
