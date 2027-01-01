"""
Contract tests for the dashboard server (ui_server.py, FastMCP + Prefab). No LLM, no internet.
They use FastMCP's in-memory client, which talks MCP to the server exactly like the agent does.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastmcp import Client
from starlette.testclient import TestClient

import cases
import ui_server


@pytest.fixture(autouse=True)
def store_with_one_case(tmp_path, monkeypatch):
    monkeypatch.setattr(cases, "CASES_FILE", tmp_path / "cases.json")
    cases.create_case("Fake SBI KYC email", 95, "LIKELY SCAM", "SBI", ["onlinesbi-kyc-verify.in"], ["Lookalike domain"])


def run(coroutine_function):
    async def go():
        async with Client(ui_server.mcp) as client:
            return await coroutine_function(client)
    return asyncio.run(go())


def test_dashboard_tool_is_an_mcp_app():
    async def check(client):
        tools = {t.name: t for t in await client.list_tools()}
        uri = tools["show_dashboard"].meta["ui"]["resourceUri"]            # the tool points to its UI ...
        page = (await client.read_resource(uri))[0]                        # ... and that UI really exists
        return tools, uri, page
    tools, uri, page = run(check)
    assert set(tools) == {"show_dashboard"}
    assert uri.startswith("ui://") and "<html" in page.text.lower()


def test_dashboard_returns_prefab_ui_and_a_summary():
    result = run(lambda client: client.call_tool("show_dashboard", {}))
    assert not result.is_error and "$prefab" in result.structured_content    # the UI, for the host
    assert "1 cases" in result.content[0].text                               # the summary, for the LLM
    assert "C-001" in json.dumps(result.structured_content)
    assert ui_server.UI_KEY not in json.dumps(result.structured_content)


def test_dashboard_tool_scopes_are_role_specific():
    scopes_by_role = {token["client_id"]: set(token["scopes"]) for token in ui_server.TOKENS.values()}
    assert scopes_by_role["reader"] == {"cases:read"}
    assert scopes_by_role["analyst"] == {"cases:read", "cases:write"}


def test_dashboard_update_controls_are_analyst_only(monkeypatch):
    async def call_dashboard(client):
        return await client.call_tool("show_dashboard", {})

    for scopes, can_update in ((["cases:read"], False), (["cases:read", "cases:write"], True)):
        monkeypatch.setattr(ui_server, "get_access_token", lambda scopes=scopes: SimpleNamespace(scopes=scopes))
        result = run(call_dashboard)
        rendered = json.dumps(result.structured_content)
        assert (ui_server.UI_KEY in rendered) is can_update
        assert ("Mark reported" in rendered) is can_update


def test_empty_store_shows_a_friendly_message():
    cases.CASES_FILE.write_text("[]", encoding="utf-8")
    result = run(lambda client: client.call_tool("show_dashboard", {}))
    assert "No cases yet" in json.dumps(result.structured_content)


def test_damaged_case_file_is_shown_as_an_error():
    cases.CASES_FILE.write_text("{ this is not json", encoding="utf-8")
    result = run(lambda client: client.call_tool("show_dashboard", {}, raise_on_error=False))
    assert result.is_error and "damaged" in result.content[0].text and "cases.broken-" in result.content[0].text

    page = TestClient(ui_server.mcp.http_app(), base_url=ui_server.BASE_URL).get("/dashboard")
    assert page.status_code == 500 and "damaged" in page.text and "cases.broken-" in page.text
    assert "No cases yet" not in page.text


def test_http_requests_without_a_valid_token_get_401():
    with TestClient(ui_server.mcp.http_app()) as web:
        assert web.post("/mcp", json={}).status_code == 401
        assert web.post("/mcp", json={}, headers={"Authorization": "Bearer guessed"}).status_code == 401


def test_browser_dashboard_requires_analyst_unlock_to_update():
    web = TestClient(ui_server.mcp.http_app(), base_url=ui_server.BASE_URL)
    page = web.get("/dashboard?role=analyst")
    assert page.status_code == 200 and "Fake SBI KYC email" in page.text
    assert ui_server.UI_KEY not in page.text and "Mark reported" not in page.text
    assert "Analyst token" in page.text

    reader_page = web.get("/dashboard?role=reader")
    assert reader_page.status_code == 200
    assert "Reader view" in reader_page.text
    assert "Analyst token" not in reader_page.text
    assert ui_server.UI_KEY not in reader_page.text and "Mark reported" not in reader_page.text

    reader_token = next(token for token, claims in ui_server.TOKENS.items() if claims["client_id"] == "reader")
    rejected = web.post(
        "/api/dashboard/unlock",
        data={"analyst_token": reader_token},
        headers={"Origin": ui_server.BASE_URL},
        follow_redirects=False,
    )
    assert rejected.status_code == 303 and "unlock=failed" in rejected.headers["location"]
    assert ui_server.ANALYST_SESSION_COOKIE not in web.cookies

    no_key = web.post("/api/cases/C-001/status", json={"status": "reported"})
    assert no_key.status_code == 403
    leaked_key_without_session = web.post(
        "/api/cases/C-001/status",
        json={"status": "reported"},
        headers={"X-UI-Key": ui_server.UI_KEY, "Origin": ui_server.BASE_URL},
    )
    assert leaked_key_without_session.status_code == 403

    analyst_token = next(token for token, claims in ui_server.TOKENS.items() if claims["client_id"] == "analyst")
    unlocked = web.post(
        "/api/dashboard/unlock",
        data={"analyst_token": analyst_token},
        headers={"Origin": ui_server.BASE_URL},
        follow_redirects=False,
    )
    assert unlocked.status_code == 303 and ui_server.ANALYST_SESSION_COOKIE in web.cookies
    analyst_page = web.get("/dashboard")
    assert ui_server.UI_KEY in analyst_page.text and "Mark reported" in analyst_page.text

    action_headers = {"X-UI-Key": ui_server.UI_KEY, "Origin": ui_server.BASE_URL}
    good = web.post("/api/cases/C-001/status", json={"status": "reported"}, headers=action_headers)
    assert good.json()["status"] == "reported"
    bad = web.post("/api/cases/C-001/status", json={"status": "deleted"}, headers=action_headers)
    assert bad.status_code == 400 and "must be one of" in bad.json()["error"]
    missing = web.post("/api/cases/C-999/status", json={"status": "closed"}, headers=action_headers)
    assert missing.status_code == 400 and "does not exist" in missing.json()["error"]

    locked = web.post(
        "/api/dashboard/lock",
        headers={"Origin": ui_server.BASE_URL},
        follow_redirects=False,
    )
    assert locked.status_code == 303
    after_lock = web.post("/api/cases/C-001/status", json={"status": "closed"}, headers=action_headers)
    assert after_lock.status_code == 403
