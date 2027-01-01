"""
Contract tests for the Scam Shield case server (server.py, official MCP SDK). No LLM and (almost) no internet: they call the
server's tools through the official MCP SDK client (in memory), exactly as an MCP client would.

Run:  pytest -v
"""

import asyncio
import json
import threading

import mcp.types as mt
import pytest
from mcp import Client
from starlette.testclient import TestClient

import cases
import checks
import server


@pytest.fixture(autouse=True)
def fresh_store(tmp_path, monkeypatch):
    """Every test gets its own empty case file, and the analyst role unless it says otherwise."""
    monkeypatch.setattr(cases, "CASES_FILE", tmp_path / "cases.json")
    monkeypatch.setenv("SCAM_SHIELD_LOCAL_ROLE", "analyst")


class Result:
    """What a tool call returned, in an easy shape for the tests."""

    def __init__(self, raw: mt.CallToolResult, asked: list):
        self.is_error = raw.is_error
        self.text = " ".join(getattr(c, "text", "") for c in raw.content)
        self.structured_content = raw.structured_content
        self.approval_asked = asked
        if raw.structured_content and "result" in raw.structured_content:
            self.data = raw.structured_content["result"]          # tools that return a list
        elif raw.structured_content:
            self.data = raw.structured_content
        else:
            try:
                self.data = json.loads(self.text)                  # tools that return a dict send JSON text
            except ValueError:
                self.data = None


def call(tool: str, arguments: dict | None = None, approve: bool | None = None) -> Result:
    """Call one tool and return the result. `approve` is the human's answer if approval is asked."""
    asked = []

    async def human(context, params):
        asked.append(params.message)
        return mt.ElicitResult(action="accept", content={"approve": bool(approve)})

    async def go():
        async with Client(server.mcp, elicitation_callback=human) as client:
            return await client.call_tool(tool, arguments or {})

    return Result(asyncio.run(go()), asked)


def text(result: Result) -> str:
    return result.text


def new_case(**changes):
    arguments = {"title": "Fake SBI KYC email", "risk_score": 95, "verdict": "LIKELY SCAM", "brand": "SBI",
                 "domains": ["onlinesbi-kyc-verify.in"], "evidence": ["Lookalike SBI domain"]}
    arguments.update(changes)
    return call("create_case", arguments)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def test_all_tools_are_discoverable_with_safety_hints():
    async def go():
        async with Client(server.mcp) as client:
            return {t.name: t for t in (await client.list_tools()).tools}
    tools = asyncio.run(go())
    assert set(tools) == {"analyze_message", "expand_short_link", "check_domain_age", "calculate_risk_score",
                          "create_case", "read_case", "list_cases", "update_case", "delete_case"}
    assert tools["delete_case"].annotations.destructive_hint is True
    assert tools["read_case"].annotations.read_only_hint is True


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

def test_crud_round_trip():
    created = new_case()
    assert not created.is_error and created.data["id"] == "C-001"

    assert call("read_case", {"case_id": "C-001"}).data["title"] == "Fake SBI KYC email"
    assert call("read_case", {"case_id": "c-001"}).data["id"] == "C-001"   # lower case is accepted

    updated = call("update_case", {"case_id": "C-001", "status": "reported", "note": "Reported on 1930"})
    assert updated.data["status"] == "reported" and updated.data["notes"][0]["text"] == "Reported on 1930"
    assert len(call("list_cases", {"status": "reported"}).data) == 1

    deleted = call("delete_case", {"case_id": "C-001"}, approve=True)
    assert not deleted.is_error and deleted.approval_asked
    assert call("list_cases").data == []


@pytest.mark.parametrize("name, brand", [
    ("India Post Delivery", "India Post"),
    ("Axis Bank", "Axis Bank"),
    ("SBI Alerts", "SBI"),
    ("Miss Bina", None),          # 'missbina' contains 'sbi', but this is not a bank
])
def test_sender_brand_is_found_when_written_with_a_space(name, brand):
    sender = checks.analyze_message(f'From: "{name}" <someone@example.com>\nHello')["sender"]
    assert sender["claims_brand"] == brand
    assert sender["address_is_official"] is (False if brand else None)


def test_ids_keep_counting_after_a_delete():
    new_case(), new_case()
    call("delete_case", {"case_id": "C-001"}, approve=True)
    assert new_case().data["id"] == "C-003"   # never reuses C-002 or C-001


# ---------------------------------------------------------------------------
# Permission and approval
# ---------------------------------------------------------------------------

def test_reader_cannot_change_anything(monkeypatch):
    new_case()
    monkeypatch.setenv("SCAM_SHIELD_LOCAL_ROLE", "reader")
    for tool, arguments in [("create_case", {"title": "x", "risk_score": 1, "verdict": "LOOKS SAFE"}),
                            ("update_case", {"case_id": "C-001", "status": "closed"}),
                            ("delete_case", {"case_id": "C-001"})]:
        result = call(tool, arguments, approve=True)
        assert result.is_error and "Permission denied" in text(result) and "Do not retry" in text(result)
        assert not result.approval_asked            # a reader is refused before anyone is asked
    assert call("read_case", {"case_id": "C-001"}).data["status"] == "open"   # nothing changed


def test_reader_may_still_read(monkeypatch):
    new_case()
    monkeypatch.setenv("SCAM_SHIELD_LOCAL_ROLE", "reader")
    assert not call("read_case", {"case_id": "C-001"}).is_error
    assert not call("list_cases").is_error


def test_tokens_decide_the_role(monkeypatch):
    monkeypatch.setattr(server, "TOKENS", {"reader-token": [server.READ], "analyst-token": [server.READ, server.WRITE]})
    verify = lambda token: asyncio.run(server.StaticTokens().verify_token(token))
    assert verify("guessed-token") is None                      # unknown token: refused
    assert verify("reader-token").scopes == ["cases:read"]
    assert verify("analyst-token").scopes == ["cases:read", "cases:write"]


def test_http_requests_without_a_valid_token_get_401():
    with TestClient(server.mcp.streamable_http_app()) as web:
        assert web.post("/mcp", json={}).status_code == 401
        assert web.post("/mcp", json={}, headers={"Authorization": "Bearer guessed"}).status_code == 401


def test_declined_delete_keeps_the_case():
    new_case()
    result = call("delete_case", {"case_id": "C-001"}, approve=False)
    assert result.is_error and "did NOT approve" in text(result)
    assert "Delete case C-001" in result.approval_asked[0]
    assert call("read_case", {"case_id": "C-001"}).data["id"] == "C-001"


# ---------------------------------------------------------------------------
# Errors that tell the model what to do next
# ---------------------------------------------------------------------------

def test_missing_case_says_what_to_do():
    result = call("read_case", {"case_id": "C-404"})
    assert result.is_error and "does not exist" in text(result) and "list_cases" in text(result)


@pytest.mark.parametrize("bad_id", ["../../.env", "C-1;rm -rf", "", "C-00000001", "DROP TABLE"])
def test_strange_case_ids_are_refused(bad_id):
    result = call("read_case", {"case_id": bad_id})
    assert result.is_error and "not a valid case ID" in text(result)


@pytest.mark.parametrize("changes, expected", [
    ({"risk_score": 150}, "0 to 100"),
    ({"verdict": "maybe"}, "LIKELY SCAM, SUSPICIOUS or LOOKS SAFE"),
    ({"title": "   "}, "title"),
])
def test_bad_case_values_are_explained(changes, expected):
    result = new_case(**changes)
    assert result.is_error and expected in text(result)


def test_wrong_argument_type_is_rejected_by_the_schema():
    result = new_case(risk_score="very high")
    assert result.is_error and "risk_score" in text(result)


def test_unsupported_domain_ending_says_do_not_retry(monkeypatch):
    monkeypatch.setattr(checks, "_rdap_servers", {"com": "https://rdap.example/"})   # no network needed
    result = call("check_domain_age", {"domain": "indiapost-parcel.co"})
    assert result.is_error and "no RDAP service" in text(result) and "Do not retry" in text(result)


def test_empty_message_is_explained():
    result = call("analyze_message", {"text": "   "})
    assert result.is_error and "empty" in text(result)


def test_private_network_links_are_not_followed():
    result = call("expand_short_link", {"url": "http://127.0.0.1:8000/dashboard"})
    assert not result.is_error
    assert result.data["hops"][0]["status"] == "blocked" and "private network" in result.data["note"]


# ---------------------------------------------------------------------------
# File safety
# ---------------------------------------------------------------------------

GOOD_CASE = {"id": "C-001", "title": "Fake SBI KYC email", "verdict": "LIKELY SCAM", "risk_score": 95, "brand": "SBI",
             "domains": [], "evidence": [], "status": "open", "notes": [], "created_at": "x", "updated_at": "x"}


@pytest.mark.parametrize("damaged", [
    b"{ this is not json",
    b"",                                                       # blank: we never save a file like this
    b'{"id": "C-001"}',                                        # JSON, but not a list
    b'[{"id": "C-001"}]',                                      # a case with fields missing
    b'["C-001"]',
    b"\xff\xfe[]",                                             # not UTF-8
])
def test_damaged_case_file_is_reported_and_never_overwritten(tmp_path, damaged):
    cases.CASES_FILE.write_bytes(damaged)
    for tool, arguments in [("list_cases", {}),
                            ("list_cases", {}),                # the second call must not say "no cases" either
                            ("read_case", {"case_id": "C-001"}),
                            ("create_case", {"title": "x", "risk_score": 1, "verdict": "LOOKS SAFE"}),
                            ("update_case", {"case_id": "C-001", "status": "closed"}),
                            ("delete_case", {"case_id": "C-001"})]:
        result = call(tool, arguments, approve=True)
        assert result.is_error and "damaged" in text(result) and "Do not retry" in text(result)
        assert not result.approval_asked
        backups = list(tmp_path.glob("cases.broken-*.json"))
        assert len(backups) == 1 and str(backups[0].resolve()) in text(result)   # one backup, and its real path
        assert backups[0].read_bytes() == damaged
        assert cases.CASES_FILE.read_bytes() == damaged


def test_cases_work_again_after_the_file_is_repaired():
    cases.CASES_FILE.write_text(json.dumps([GOOD_CASE])[:-1], encoding="utf-8")   # the last ']' is missing
    assert call("list_cases").is_error
    cases.CASES_FILE.write_text(json.dumps([GOOD_CASE]), encoding="utf-8")
    assert [c["id"] for c in call("list_cases").data] == ["C-001"]
    assert new_case().data["id"] == "C-002"


def test_missing_case_file_is_a_new_empty_store():
    assert call("list_cases").data == []


def test_parallel_writes_do_not_lose_cases():
    threads = [threading.Thread(target=cases.create_case, args=(f"Case {i}", 50, "SUSPICIOUS")) for i in range(25)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    saved = json.loads(cases.CASES_FILE.read_text(encoding="utf-8"))
    assert len(saved) == 25 and len({c["id"] for c in saved}) == 25


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("domain, verdict, brand", [
    ("onlinesbi-kyc-verify.in", "lookalike", "SBI"),
    ("hdfcbnak.com", "lookalike", "HDFC Bank"),
    ("amaz0n.in", "lookalike", "Amazon"),
    ("xn--pple-43d.com", "lookalike", None),          # аpple.com with a Cyrillic 'а'
    ("github.com", "official", "GitHub"),
    ("mail.google.com", "official", "Google"),
    ("example.org", "no_brand_match", None),
])
def test_lookalike_domains(domain, verdict, brand):
    found = checks.lookalike(domain)
    assert (found["verdict"], found["brand"]) == (verdict, brand)


def test_analyze_message_finds_the_scam_signals():
    result = call("analyze_message", {"text": open("samples/scam_sbi.txt", encoding="utf-8").read()})
    data = result.data
    assert data["sender"]["claims_brand"] == "SBI" and data["sender"]["address_is_official"] is False
    assert "onlinesbi-kyc-verify.in" in [link["domain"] for link in data["links"]]
    assert data["red_flag_count"] >= 4


def test_risk_score_is_fixed_and_explained():
    scam = call("calculate_risk_score", {"lookalike_brand": "SBI", "unregistered_domain": True,
                                         "sender_mismatch": True, "asks_for_credentials": True}).data
    safe = call("calculate_risk_score", {"all_domains_official": True, "red_flag_count": 2}).data
    assert scam["risk_level"] == "HIGH" and scam["risk_score"] == 90 and len(scam["breakdown"]) == 4
    assert safe["risk_level"] == "LOW" and safe["risk_score"] == 0
