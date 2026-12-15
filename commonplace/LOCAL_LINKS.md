# Private suggestions and local links

The planner owner can set `SAT_DATE_HELPERS` to a private pipe-separated list
of names. Saturday rotates the suggestion by calendar week. A suggested name
is never a childcare confirmation. The Time and Review pages use up to seven
days of fresh calendar coverage and exclude all-day events, unknown times,
blackouts, scheduled family outings and overlapping private time. There are no
background writes or new notifications. These ideas assume a Tuesday/Thursday
routine, with work on Wednesday and Friday.

Karakeep import is off by default. Enable it in Sources. Create a private,
top-level manual list called **Commonplace** with no collaborators, invitations
or RSS token. Only links added after connection by the matching account can
provide a title for review. Removing a bookmark or disconnecting removes
pending drafts at the next refresh. Kept notes are independent. Imported
titles may themselves contain private information. Keep only what you want
available to the private library. No web page, browser history, notes or
URLs are requested by this adapter.

## Optional chat status server

Use `chat_bridge.py` with the MCP Python SDK 1.x, Starlette and Uvicorn. Bind
the container to the chat network namespace with no published ports. The
service listens only on 127.0.0.1:18767. Mount a random 32-byte hex key as
`/run/secrets/chat` and the dedicated `chat-status` directory read-only as
`/status`. Configure `LIBRARY_URL` and `LISTENER_URL` as private HTTPS tailnet
base URLs. Never mount a database, service credentials or the Docker socket.
Use a private admin-only MCP connection at `http://127.0.0.1:18767/mcp` with
bearer auth. A missing or 15-minute-old snapshot reports unknown.

To opt into snapshots create `/srv/stacks/commonplace/chat-status` for the
refresh service and allow just that path in its systemd ReadWritePaths.
The refresh timestamp and two service health flags are the complete snapshot.
In chat the model sees those results and private links. Personal questions
are answered in the authenticated Commonplace search page. The bridge cannot
read content or take actions.
