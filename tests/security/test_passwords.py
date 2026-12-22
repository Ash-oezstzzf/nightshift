"""scrypt password hashing (C-01, C-02)."""

from __future__ import annotations

import base64

import pytest

from nightshift.security import passwords
from nightshift.security.passwords import (
    PasswordPolicyError,
    check_new_password,
    generate_password,
    hash_password,
    is_valid_hash,
    parse_hash,
    verify_password,
)

GOOD = "correct-horse-battery"


def test_c01_hash_format_and_parameters() -> None:
    stored = hash_password(GOOD)
    parts = stored.split("$")
    assert parts[:4] == ["scrypt", str(passwords.SCRYPT_N), "8", str(passwords.SCRYPT_P)]
    assert len(base64.b64decode(parts[4])) == 16
    assert len(base64.b64decode(parts[5])) == 32
    assert hash_password(GOOD) != stored  # random salt


def test_c01_verify_right_and_wrong() -> None:
    stored = hash_password(GOOD)
    assert verify_password(GOOD, stored)
    assert not verify_password(GOOD + "x", stored)
    assert not verify_password("", stored)
    assert not verify_password("x" * 500, stored)


@pytest.mark.parametrize("bad", ["", "short", "x" * 11, "x" * 129])
def test_c01_policy_12_to_128(bad: str) -> None:
    with pytest.raises(PasswordPolicyError):
        check_new_password(bad)
    with pytest.raises(PasswordPolicyError):
        hash_password(bad)


def test_c01_policy_bounds_accepted() -> None:
    check_new_password("copper lantn")
    check_new_password("copper lantern  " * 8)


@pytest.mark.parametrize(
    "password",
    ["P@ssw0rd2026!", "nightshift-2026", "passwordpassword", "2026-12-23-0000", "alma-alma-2026", "Qwerty-Admin-1"],
)
def test_easy_passwords_are_refused(password: str) -> None:
    with pytest.raises(PasswordPolicyError, match="easy to guess"):
        check_new_password(password, username="alma")


def test_generated_passwords_always_pass() -> None:
    for _ in range(500):
        check_new_password(generate_password(), username="alma")


def test_c01_generated_passwords_are_long_and_random() -> None:
    a, b = generate_password(), generate_password()
    assert a != b
    assert len(a) == 24
    check_new_password(a)


def test_c02_unknown_user_runs_the_dummy_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    passwords.warm_up()
    calls: list[int] = []
    real = passwords._scrypt

    def counting(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
        calls.append(n)
        return real(password, salt, n, r, p)

    monkeypatch.setattr(passwords, "_scrypt", counting)
    assert verify_password(GOOD, None) is False
    assert calls == [passwords.SCRYPT_N]  # the same work as a real check
    assert verify_password(GOOD, "garbage") is False
    assert calls == [passwords.SCRYPT_N, passwords.SCRYPT_N]


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "bcrypt$1$2$3$4$5",
        "scrypt$16384$8$1$!!$AAAA",
        "scrypt$abc$8$1$AAAA$AAAA",
        "scrypt$1048576$8$1$" + base64.b64encode(b"s" * 16).decode() + "$" + base64.b64encode(b"h" * 32).decode(),
        "scrypt$16383$8$1$" + base64.b64encode(b"s" * 16).decode() + "$" + base64.b64encode(b"h" * 32).decode(),
        "scrypt$16384$99$1$" + base64.b64encode(b"s" * 16).decode() + "$" + base64.b64encode(b"h" * 32).decode(),
        "scrypt$16384$8$1$" + base64.b64encode(b"s" * 4).decode() + "$" + base64.b64encode(b"h" * 32).decode(),
        "scrypt$16384$8$1$" + base64.b64encode(b"s" * 16).decode() + "$" + base64.b64encode(b"h" * 8).decode(),
    ],
)
def test_c01_malformed_or_unsafe_hashes_are_rejected(stored: str) -> None:
    assert parse_hash(stored) is None
    assert not is_valid_hash(stored)
    assert verify_password(GOOD, stored) is False


def test_c01_non_string_inputs() -> None:
    assert parse_hash(None) is None  # type: ignore[arg-type]
    assert verify_password(None, hash_password(GOOD)) is False  # type: ignore[arg-type]
    with pytest.raises(PasswordPolicyError):
        check_new_password(123)  # type: ignore[arg-type]
