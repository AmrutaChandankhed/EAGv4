"""
cases.py - the fraud case store: Create, Read, Update and Delete cases in ONE JSON file.

Safety details (each one is covered by a test):
  - Case IDs must look like 'C-001'. Anything else (for example '../../secrets') is refused.
  - Saving writes a temporary file first and then swaps it in, so a crash never leaves half a file.
  - A lock stops two requests from writing at the same time.
  - If the file is broken (not valid JSON), it is kept as a backup and a fresh, empty store is started.
"""

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

CASES_FILE = Path(os.getenv("CASES_FILE", Path(__file__).parent / "data" / "cases.json"))
STATUSES = ("open", "reported", "closed")
CASE_ID = re.compile(r"C-\d{3,6}")
MAX_NOTE = 2_000

_lock = threading.Lock()


class CaseError(Exception):
    """A case operation failed. The message tells the model what to do next."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load() -> list:
    if not CASES_FILE.exists():
        return []
    try:
        data = json.loads(CASES_FILE.read_text(encoding="utf-8") or "[]")
        if not isinstance(data, list):
            raise ValueError("the file must contain a list of cases")
        return data
    except ValueError:
        backup = CASES_FILE.with_name(f"cases.broken-{datetime.now():%Y%m%d-%H%M%S}.json")
        CASES_FILE.replace(backup)
        print(f"WARNING: {CASES_FILE.name} was broken. Kept it as {backup.name} and started an empty store.")
        return []


def _save(cases: list) -> None:
    CASES_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = CASES_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(CASES_FILE)   # an atomic swap: the file is either the old version or the new one, never half


def _check_id(case_id) -> str:
    case_id = str(case_id or "").strip().upper()
    if not CASE_ID.fullmatch(case_id):
        raise CaseError(f"'{case_id}' is not a valid case ID. IDs look like 'C-001'. Call list_cases to see the real IDs.")
    return case_id


def _find(cases: list, case_id: str) -> dict:
    for case in cases:
        if case["id"] == case_id:
            return case
    raise CaseError(f"Case {case_id} does not exist. Call list_cases to see the IDs that do.")


# ---------------------------------------------------------------------------
# The four operations
# ---------------------------------------------------------------------------

def create_case(title: str, risk_score: int, verdict: str, brand: str = "", domains: list | None = None,
                evidence: list | None = None) -> dict:
    title = str(title or "").strip()[:200]
    if not title:
        raise CaseError("'title' is empty. Give the case a short title, e.g. 'Fake SBI KYC email'.")
    if isinstance(risk_score, bool) or not isinstance(risk_score, int) or not 0 <= risk_score <= 100:
        raise CaseError(f"'risk_score' must be a whole number from 0 to 100, got {risk_score!r}. Use the score from calculate_risk_score.")
    verdict = str(verdict or "").strip().upper()
    if verdict not in ("LIKELY SCAM", "SUSPICIOUS", "LOOKS SAFE"):
        raise CaseError(f"'verdict' must be LIKELY SCAM, SUSPICIOUS or LOOKS SAFE, got {verdict!r}.")

    with _lock:
        cases = _load()
        biggest = max((int(c["id"][2:]) for c in cases), default=0)
        case = {
            "id": f"C-{biggest + 1:03d}",
            "title": title,
            "verdict": verdict,
            "risk_score": risk_score,
            "brand": str(brand or "").strip()[:60] or "None",
            "domains": [str(d)[:100] for d in (domains or [])][:10],
            "evidence": [str(e)[:300] for e in (evidence or [])][:10],
            "status": "open",
            "notes": [],
            "created_at": _now(),
            "updated_at": _now(),
        }
        cases.append(case)
        _save(cases)
    return case


def read_case(case_id: str) -> dict:
    case_id = _check_id(case_id)
    with _lock:
        return _find(_load(), case_id)


def list_cases(status: str = "") -> list:
    status = str(status or "").strip().lower()
    if status and status not in STATUSES:
        raise CaseError(f"'status' must be one of {', '.join(STATUSES)}, or empty for all cases. Got {status!r}.")
    with _lock:
        cases = _load()
    return [c for c in cases if not status or c["status"] == status]


def update_case(case_id: str, status: str = "", note: str = "") -> dict:
    case_id = _check_id(case_id)
    status = str(status or "").strip().lower()
    note = str(note or "").strip()
    if not status and not note:
        raise CaseError("Nothing to update. Pass a new 'status' (open, reported, closed) and/or a 'note'.")
    if status and status not in STATUSES:
        raise CaseError(f"'status' must be one of {', '.join(STATUSES)}. Got {status!r}.")
    if len(note) > MAX_NOTE:
        raise CaseError(f"The note is too long ({len(note)} characters). Keep it under {MAX_NOTE}.")

    with _lock:
        cases = _load()
        case = _find(cases, case_id)
        if status:
            case["status"] = status
        if note:
            case["notes"].append({"at": _now(), "text": note})
        case["updated_at"] = _now()
        _save(cases)
    return case


def delete_case(case_id: str) -> dict:
    case_id = _check_id(case_id)
    with _lock:
        cases = _load()
        case = _find(cases, case_id)
        cases.remove(case)
        _save(cases)
    return case
