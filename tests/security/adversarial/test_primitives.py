"""Small building blocks: patterns, password storage, headers and the moment a proposal appears."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from nightshift.contracts import is_evidence_id
from nightshift.security import passwords
from nightshift.security.middleware import API_CSP, HTML_CSP, REQUEST_ID_RE
from nightshift.security.passwords import PasswordPolicyError, hash_password, parse_hash, verify_password
from nightshift.security.users import UserStore
from tests import REAL_SCRYPT
from tests.api.conftest import ApiFactory, break_checkout, start_incident, wait_status


def test_scrypt_cost_meets_the_asvs_table(monkeypatch: pytest.MonkeyPatch) -> None:
    # QA-17: the scrypt cost is below every row of the ASVS 5.0 appendix C table
    n, r, p = REAL_SCRYPT
    assert r == 8
    assert n >= {1: 2**17, 2: 2**16}.get(p, 2**15)
    monkeypatch.setattr(passwords, "SCRYPT_N", n)
    monkeypatch.setattr(passwords, "SCRYPT_P", p)
    stored = hash_password("copper-meadow-417")
    parsed = parse_hash(stored)
    assert parsed is not None and parsed[:3] == REAL_SCRYPT
    assert verify_password("copper-meadow-417", stored) and not verify_password("copper-meadow-418", stored)


def test_patterns_refuse_a_trailing_newline() -> None:
    # QA-25: $ with match() also accepts one trailing newline
    assert not REQUEST_ID_RE.match("abcdefgh\n")
    assert not is_evidence_id("change:deploy:checkout:v2.3.1\n")


@pytest.mark.parametrize("password", ["password1234", "123456789012", "nightshift123", "aaaaaaaaaaaa"])
def test_common_passwords_are_refused(tmp_path: Path, password: str) -> None:
    # QA-26: only the length of a new password is checked
    with pytest.raises(PasswordPolicyError):
        UserStore(tmp_path / "users.json").add("bob", "approver", password)


def test_the_api_policy_forbids_a_base_element() -> None:
    # QA-31: ASVS 5.0 3.4.3 asks for base-uri 'none' in every policy
    # Pages keep 'self' because Angular needs its own <base href> (accepted risk R-12).
    assert "base-uri 'none'" in API_CSP
    assert "base-uri 'self'" in HTML_CSP


async def test_a_visible_proposal_can_be_approved_at_once(
    make_api: ApiFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow disk is simulated so that the short window is hit every time."""
    # QA-30: the proposal is visible while the finished run still holds the slot
    api = await make_api()
    operator, approver = await api.client("operator"), await api.client("approver")
    await break_checkout(operator)
    real = api.manager.record

    async def slow_record(action: str, *args: Any, **kwargs: Any) -> None:
        if action == "investigation.finished":
            await asyncio.sleep(0.3)
        await real(action, *args, **kwargs)

    monkeypatch.setattr(api.manager, "record", slow_record)
    incident_id = await start_incident(operator)
    sha = (await wait_status(api, incident_id, "awaiting_approval"))["proposal_sha256"]
    r = await approver.post(f"/api/v1/incidents/{incident_id}/approve", json={"proposal_sha256": sha})
    assert r.status_code == 200, r.text
