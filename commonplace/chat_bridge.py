"""Private, content-free MCP companion. Never mount Listener or Commonplace data here."""
import hmac
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit


def service_status(name, path=Path("/status/health.json")):
    try:
        data = json.loads(path.read_bytes())
        if not 0 <= time.time() - data["as_of"] < 900:
            return "unknown"
        if data[name] is True:
            return "healthy"
        if data[name] is False:
            return "check the app"
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        pass
    return "unknown"


def private_link(name):
    link = os.environ[name]
    parsed = urlsplit(link)
    if (parsed.scheme != "https" or not (parsed.hostname or "").endswith(".ts.net")
            or parsed.username or parsed.query or parsed.fragment):
        raise ValueError("Private tailnet URL required")
    return link.rstrip("/") + "/"


def serve():
    import uvicorn
    from mcp.server.fastmcp import FastMCP
    from starlette.responses import PlainTextResponse

    key = Path("/run/secrets/chat").read_bytes().strip()
    if len(key) < 40:
        raise ValueError("Missing local secret")
    mcp = FastMCP("Household", stateless_http=True, json_response=True, log_level="WARNING")

    @mcp.tool()
    def listener_health() -> dict:
        """Check Listener processing health. Use the private review link to check voices or TV state."""
        return {"processing": service_status("listener"), "review": private_link("LISTENER_URL") + "listening"}

    @mcp.tool()
    def commonplace_health() -> dict:
        """Check library refresh and open private search. Ask personal questions only inside the library."""
        return {"refresh": service_status("library"), "ask_locally": private_link("LIBRARY_URL") + "#ask"}

    app = mcp.streamable_http_app()

    async def authenticate(scope, receive, send):
        if scope["type"] == "http":
            values = [value for name, value in scope["headers"] if name.lower() == b"authorization"]
            if len(values) != 1 or not hmac.compare_digest(values[0], b"Bearer " + key):
                return await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
        return await app(scope, receive, send)

    uvicorn.run(authenticate, host="127.0.0.1", port=18767, access_log=False, log_level="warning")


if __name__ == "__main__":
    serve()
