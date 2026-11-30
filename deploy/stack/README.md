# Deploying behind Tailscale

This folder is one way to run Saturday Planner for a household: the app next to a Tailscale
sidecar, reachable only on your tailnet at its own name, with sign-in by tailnet identity.

```bash
mkdir -p /srv/stacks/saturday && cd /srv/stacks/saturday
curl -fsSLO https://raw.githubusercontent.com/jbarnell1/saturday-planner/main/deploy/stack/compose.yaml
curl -fsSLO https://raw.githubusercontent.com/jbarnell1/saturday-planner/main/deploy/stack/serve.json
curl -fsSLO https://raw.githubusercontent.com/jbarnell1/saturday-planner/main/deploy/stack/check.sh
curl -fsSLO https://raw.githubusercontent.com/jbarnell1/saturday-planner/main/deploy/stack/set-key.sh
curl -fsSL -o .env https://raw.githubusercontent.com/jbarnell1/saturday-planner/main/deploy/stack/env.example
chmod 600 .env && chmod +x check.sh set-key.sh && mkdir -p data seed tailscale && sudo chown 1000 data
# edit .env: TS_AUTHKEY, TAILNET, ANTHROPIC_API_KEY
# put your seed file at seed/seed.yaml (docs/SEED.md)
docker compose up -d
```

Then open `https://saturday.<your tailnet>`.

## Adding the API key later

`sudo ./set-key.sh` asks for the key without showing it, saves it in `.env` and restarts the
app. Until then the rules engine plans alone and the planning page says so.

## Looking up opening hours

`sudo ./set-key.sh maps` stores a Google Maps Platform key the same way. To make one: in the
Google Cloud console pick or create a project with billing enabled, enable "Places API (New)",
create an API key under Credentials, and restrict it to that one API. Google gives 1,000 free
lookups of each kind a month and the planner stops itself at 800. Without the key, hours are
typed in and confirmed by hand.

For Google's drive times as well, enable "Routes API" on the same project and add it to the
key's API restrictions. Nothing else changes: once home is set, the drive to each matched place
out of town is asked from Google when plans are worked on. Settings, Google Maps lookups says
whether it is working.

## How sign-in works here

`tailscale serve` terminates HTTPS and adds a `Tailscale-User-Login` header to every request
from a person on your tailnet. The app listens on loopback inside the sidecar's network
namespace, so serve is the only way in, and it trusts that header.

- List the adults under `users:` in your seed file with their tailnet login as `identity`, or
  add them later under Settings, People.
- On a fresh install with no users at all, the first person to open the app becomes the planner.
- Someone on the tailnet who is not listed sees "Not on the list".
- Tagged devices have no user login, so they cannot sign in.

## Nudges

If you run ntfy in Docker on the same machine, set `NTFY_NETWORK` to its network and
`SAT_NTFY_URL=http://ntfy/<topic>`. If you do not, delete the `notify` network from
`compose.yaml` and leave `SAT_NTFY_URL` empty: nudges then stay inside the app.

## Moving it

Everything is in this one folder. Stop it, copy the folder to another machine, start it. The
`tailscale/` folder carries the node's identity, so the address does not change. Never run two
copies at once.

## Checking it

`./check.sh` exits 0 when the app answers inside the stack and has an idea bank.
