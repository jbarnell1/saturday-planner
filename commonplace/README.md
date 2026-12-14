# Commonplace

Standalone single-owner personal library. Saturday is an optional client. PostgreSQL holds a graph of notes and explicit bidirectional links. A separate table holds a replaceable, expiring view of approved categories and dates. Postgres is enough for topic browsing, weekly review, follow-ups and link traversal. There is no embedding model, external LLM, autonomous action or push feed. Browser search runs on the loaded owner page without putting search terms in URLs.

## Private deployment

Run this directory as its own Compose project. Create mode 0700 directories `private`, `brief` and `run` owned by uid 1000. Generate distinct long random values in `private/db` and `private/feeds`. Make the first readable by the database container and the second readable only by uid 1000. Keep the parent directory private. Create `private/portal.env` with `CP_LOGIN` set to the exact Tailscale login of the library owner and `CP_ORIGIN` to the full HTTPS origin without a trailing slash. Use `docker compose up -d --build --wait`. Point Tailscale Serve on this private origin at `http://127.0.0.1:18881`. The web process trusts identity headers from Serve. Keep the loopback port local and use a server with trusted local users. Never expose it through Funnel. Back up Postgres with pg_dump to separately protected storage. The database and downloaded ZIPs contain plaintext. Keep them off public sync drives.

For Saturday mount only `brief` into the app at `/run/commonplace:ro`. Set `SAT_COMMONPLACE_SOCKET=/run/commonplace/api.sock`, `SAT_COMMONPLACE_URL` to the independent private app URL, and `SAT_CONTEXT_OWNER` to the matching trusted planner ID. Use matching time zones. The brief socket serves only GET /v1/brief. Keep `run` private to the library and its feed writer. A read-only bind alone does not restrict socket operations. Browser access is gated independently of Saturday. Revoke access before replacing a planner database or changing the owner.

## Feeds

The optional Linux timer assumes Compose installations under /srv/stacks and the container names in refresh.py. Adapt the fixed readers to your installation. Install refresh.py as root-owned /usr/local/lib/commonplace/refresh.py and both units into /etc/systemd/system. Set CP_OWNER in /etc/commonplace-refresh to match SAT_CONTEXT_OWNER, CP_ZONE to match the library, and CP_DEVICE to the approved Listener device if used. Run systemctl daemon-reload and systemctl enable --now commonplace-refresh.timer. This adapter needs privileged Docker access. Keep the script, unit files and configuration administrator-controlled. No web container receives the Docker socket.

* Saturday supplies planned time and due follow-ups. Skylight supplies busy days and dinner presence from Saturday's existing snapshot, with a six-hour freshness limit. Doc Keeper supplies approaching household deadline types and dates. These three start enabled. Use only for sources this owner can already access.
* Listener, SelfKept and Buoy start disabled. Listener requires a local database at /srv/stacks/listener/data/listener.db and a marked, same-day, single-self-speaker clip with an unresolved high-confidence task. It can only prompt a manual review. No transcript, speaker vector or quote reaches Commonplace.
* SelfKept matches a unique account by planner email and emits a lighter-day flag for a score over ten points below the preceding two-week mean, with at least seven prior days. Buoy uses the same identity rule and a 90% primary budget threshold for free ideas. Neither sends amounts or scores. Flags still reveal sensitive context. Leave them off unless wanted.
* Every five minutes the adapter asks for enabled revisions. Typed batches replace the previous snapshot atomically. Errors clear it or it expires in at most twenty minutes. The next refresh cleans expired facts. Disconnecting immediately removes the facts and invalidates outstanding writes. Stale, unavailable and disconnected feeds never cause actions. No advice is evidence of completion, mood, available money or consent.

## Operations

Run `sed 's/from \. import api/from commonplace import api/' check.py | docker compose exec -T library python -` for an isolated rollback-only database check. Run the repository test suite for the owner boundary, failure fallback and vault.

To extend the library add an allowlisted vocabulary, an isolated reader and a rule in knowledge.py. Enable sensitive inputs only through the owner page. Keep raw text and model output outside the feed schema. The internal brief endpoint emits at most one tip. Additional consumers need a separate scoped interface and consent before sharing.

Export creates an offline Markdown folder with Home, topics, ISO week pages and linked notes. Only saved notes leave the service. The export does not sync back. Forgetting removes the active note and its edges. Existing exports and historical backups retain their copies until separately removed.
