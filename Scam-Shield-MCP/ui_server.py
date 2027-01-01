"""
ui_server.py - the Scam Shield dashboard, as its own MCP server: FastMCP + Prefab.

Run it:   python ui_server.py     (MCP at http://127.0.0.1:8001/mcp,
                                   dashboard at http://127.0.0.1:8001/dashboard)
or start both servers at once:    python start.py

Why a second server? FastMCP connects Prefab to MCP for us: @mcp.tool(app=True) registers Prefab's renderer
as a ui:// resource, marks the tool as an MCP App and sends the UI as structured content. The case and
check tools stay on the official-SDK server (server.py).

The dashboard is read-only until an analyst unlocks it. Analysts may change a case's status (never delete),
either in the unlocked browser page or in an authenticated MCP App.
"""

import os
import secrets
import sys
import time
from html import escape
from urllib.parse import parse_qs

import mcp.types as mt
from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.server.dependencies import get_access_token
from fastmcp.tools import ToolResult
from prefab_ui.app import PrefabApp
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

import cases
from dashboard import build_dashboard

load_dotenv()
HOST, PORT = "127.0.0.1", 8001
BASE_URL = f"http://{HOST}:{PORT}"
UI_KEY = secrets.token_urlsafe(16)   # new on every start; the dashboard buttons must send it back

# The same two tokens as server.py. Both may look at the dashboard; anything else gets HTTP 401.
READ, WRITE = "cases:read", "cases:write"
TOKENS = {
    token: {"client_id": role, "scopes": [READ, *([WRITE] if role == "analyst" else [])]}
    for role, token in (("reader", os.getenv("READER_TOKEN", "")), ("analyst", os.getenv("ANALYST_TOKEN", "")))
    if token
}
ANALYST_SESSION_COOKIE = "scam_shield_analyst"
ANALYST_SESSION_TTL = 30 * 60
ANALYST_SESSIONS: dict[str, float] = {}

mcp = FastMCP("Scam Shield UI", instructions="Shows the user the Scam Shield case dashboard.",
              auth=StaticTokenVerifier(tokens=TOKENS, required_scopes=[READ]))


def has_analyst_session(request: Request) -> bool:
    session_id = request.cookies.get(ANALYST_SESSION_COOKIE, "")
    expires_at = ANALYST_SESSIONS.get(session_id)
    if expires_at is None:
        return False
    if expires_at <= time.monotonic():
        ANALYST_SESSIONS.pop(session_id, None)
        return False
    return True


def current_dashboard(*, can_update: bool = False) -> PrefabApp:
    return build_dashboard(cases.list_cases(), UI_KEY if can_update else "", BASE_URL)


@mcp.tool(app=True, annotations=mt.ToolAnnotations(read_only_hint=True))
def show_dashboard() -> ToolResult:
    """Show the user the case dashboard: risk gauges, the evidence, all cases and charts."""
    try:
        all_cases = cases.list_cases()
    except cases.CaseError as error:
        raise ToolError(str(error)) from None
    summary = (f"Dashboard shown with {len(all_cases)} cases "
               f"({sum(c['status'] == 'open' for c in all_cases)} open). It is open at {BASE_URL}/dashboard.")
    # content = what the LLM reads; structured_content = the UI that the host (or browser tab) draws
    access_token = get_access_token()
    can_update = access_token is not None and WRITE in access_token.scopes
    dashboard = build_dashboard(all_cases, UI_KEY if can_update else "", BASE_URL)
    return ToolResult(content=summary, structured_content=dashboard)


# ---------------------------------------------------------------------------
# The browser tab. Our terminal agent has no MCP host to draw the UI, so it opens this page instead.
# ---------------------------------------------------------------------------

@mcp.custom_route("/dashboard", methods=["GET"])
async def dashboard_page(request: Request) -> HTMLResponse:
    role = request.query_params.get("role", "analyst")
    is_reader = role == "reader"
    can_update = not is_reader and has_analyst_session(request)
    if is_reader:
        panel = (
            '<aside class="scam-shield-access"><strong>Reader view</strong>'
            '<p>This dashboard is read-only. Analyst role required to change cases.</p></aside>'
        )
    elif can_update:
        panel = (
            '<aside class="scam-shield-access"><strong>Analyst controls unlocked</strong>'
            '<form method="post" action="/api/dashboard/lock">'
            '<button type="submit">Lock analyst controls</button></form></aside>'
        )
    else:
        panel = (
            '<aside class="scam-shield-access"><strong>Analyst access</strong>'
            '<p>Enter the analyst token to enable case status buttons. Reader tokens are view-only.</p>'
            '<form method="post" action="/api/dashboard/unlock">'
            '<label for="analyst-token">Analyst token</label> '
            '<input id="analyst-token" name="analyst_token" type="password" required autocomplete="current-password"> '
            '<button type="submit">Unlock controls</button></form>'
            '<p class="scam-shield-error" role="alert">'
            + ("Invalid analyst token." if request.query_params.get("unlock") == "failed" else "")
            + "</p></aside>"
        )
    try:
        html = current_dashboard(can_update=can_update).html()
    except cases.CaseError as error:   # a damaged case file: say so instead of showing an empty dashboard
        return HTMLResponse(f"<!doctype html><title>Scam Shield - Error</title><h1>Cases cannot be shown</h1>"
                            f"<p role='alert'>{escape(str(error))}</p>", status_code=500)
    return HTMLResponse(html.replace("<body>", f"<body>{panel}", 1))


@mcp.custom_route("/api/dashboard/unlock", methods=["POST"])
async def unlock_dashboard(request: Request) -> RedirectResponse | JSONResponse:
    if not secrets.compare_digest(request.headers.get("origin", ""), BASE_URL):
        return JSONResponse({"error": "Open the local dashboard before unlocking it."}, status_code=403)
    try:
        form = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError:
        return JSONResponse({"error": "Invalid form data."}, status_code=400)
    token = form.get("analyst_token", [""])[0]
    is_analyst = any(
        claims["client_id"] == "analyst" and secrets.compare_digest(token, known_token)
        for known_token, claims in TOKENS.items()
    )
    if not is_analyst:
        return RedirectResponse("/dashboard?unlock=failed", status_code=303)

    now = time.monotonic()
    for session_id, expires_at in list(ANALYST_SESSIONS.items()):
        if expires_at <= now:
            ANALYST_SESSIONS.pop(session_id, None)
    session_id = secrets.token_urlsafe(32)
    ANALYST_SESSIONS[session_id] = now + ANALYST_SESSION_TTL
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie(
        ANALYST_SESSION_COOKIE,
        session_id,
        max_age=ANALYST_SESSION_TTL,
        httponly=True,
        samesite="strict",
        path="/",
    )
    return response


@mcp.custom_route("/api/dashboard/lock", methods=["POST"])
async def lock_dashboard(request: Request) -> RedirectResponse | JSONResponse:
    if not secrets.compare_digest(request.headers.get("origin", ""), BASE_URL):
        return JSONResponse({"error": "Open the local dashboard before locking it."}, status_code=403)
    session_id = request.cookies.get(ANALYST_SESSION_COOKIE, "")
    ANALYST_SESSIONS.pop(session_id, None)
    response = RedirectResponse("/dashboard", status_code=303)
    response.delete_cookie(ANALYST_SESSION_COOKIE, path="/", samesite="strict")
    return response


@mcp.custom_route("/api/cases/{case_id}/status", methods=["POST"])
async def set_status_from_ui(request: Request) -> JSONResponse:
    """The dashboard buttons call this. Only status changes are allowed here, never deletes."""
    has_ui_capability = secrets.compare_digest(request.headers.get("x-ui-key", ""), UI_KEY)
    browser_session_valid = (
        request.headers.get("origin") == BASE_URL and has_analyst_session(request)
    )
    if not has_ui_capability or (request.headers.get("origin") == BASE_URL and not browser_session_valid):
        return JSONResponse({"error": "Unknown dashboard key. Reload the dashboard page."}, status_code=403)
    try:
        body = await request.json()
        case = cases.update_case(request.path_params["case_id"], status=str(body.get("status", "")),
                                 note="Status changed from the dashboard.")
    except (ValueError, AttributeError):
        return JSONResponse({"error": "Send JSON like {\"status\": \"reported\"}."}, status_code=400)
    except cases.CaseError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return JSONResponse({"id": case["id"], "status": case["status"]})


if __name__ == "__main__":
    if len(TOKENS) < 2:
        sys.exit("Set both READER_TOKEN and ANALYST_TOKEN in .env. See .env.example.")
    print(f"Dashboard: {BASE_URL}/dashboard")
    mcp.run(transport="http", host=HOST, port=PORT)
