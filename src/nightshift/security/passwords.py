"""Password hashing with scrypt from the standard library (C-01, C-02).

Format: "scrypt$16384$8$1$<salt b64>$<hash b64>" with a 16-byte random salt and a 32-byte key. The
parameters are stored with each hash so they can be raised later, but a stored hash may only use
parameters inside safe bounds: a tampered file must not be able to make one login cost minutes.

Unknown or disabled users are checked against a dummy hash with the same parameters, so a failed
login takes the same time whether or not the account exists (no user enumeration through timing).
"""

from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import hmac
import secrets

SCRYPT_N = 16_384
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32
MAXMEM = 64 * 1024 * 1024

MIN_NEW_PASSWORD = 12
MAX_PASSWORD = 128

_MAX_N = 1 << 17
_MAX_R = 16
_MAX_P = 4


class PasswordPolicyError(ValueError):
    """A new password does not meet the rules (12 to 128 characters)."""


def check_new_password(password: str) -> None:
    """Raise PasswordPolicyError unless the password may be set (length only, per ASVS 5.0 6.2)."""
    if not isinstance(password, str) or not MIN_NEW_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise PasswordPolicyError(f"passwords must be {MIN_NEW_PASSWORD} to {MAX_PASSWORD} characters")


def generate_password() -> str:
    """A random password of 24 URL-safe characters (144 bits), shown to the person once."""
    return secrets.token_urlsafe(18)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=MAXMEM, dklen=KEY_BYTES)


def hash_password(password: str) -> str:
    """Hash a new password. The policy is checked here too so no weak password is ever stored."""
    check_new_password(password)
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return "$".join(
        (
            "scrypt",
            str(SCRYPT_N),
            str(SCRYPT_R),
            str(SCRYPT_P),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def parse_hash(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    """(n, r, p, salt, digest) for a well-formed hash within safe bounds, else None."""
    parts = stored.split("$") if isinstance(stored, str) else []
    if len(parts) != 6 or parts[0] != "scrypt":
        return None
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4], validate=True)
        digest = base64.b64decode(parts[5], validate=True)
    except (ValueError, binascii.Error):
        return None
    if n < 2 or n > _MAX_N or n & (n - 1) or not 1 <= r <= _MAX_R or not 1 <= p <= _MAX_P:
        return None
    if len(salt) < SALT_BYTES or len(digest) != KEY_BYTES:
        return None
    return n, r, p, salt, digest


def is_valid_hash(stored: str) -> bool:
    return parse_hash(stored) is not None


@functools.cache
def _dummy_hash() -> str:
    """Computed once per process: a hash of a random password nobody knows."""
    return hash_password(secrets.token_urlsafe(24))


def warm_up() -> None:
    """Compute the dummy hash now (build_security calls this), so the first failed login for an
    unknown user does not take twice as long as later ones."""
    _dummy_hash()


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time check of `password` against `stored`.

    `stored=None` (unknown, disabled or locked user) runs the same scrypt work against the dummy hash
    and returns False, so the caller's timing does not depend on whether the account exists.
    """
    # An over-long or non-string input is checked as the empty string: same work, always False.
    candidate_text = password if isinstance(password, str) and len(password) <= MAX_PASSWORD else ""
    parsed = parse_hash(stored) if stored is not None else None
    real = parsed is not None
    if parsed is None:
        parsed = parse_hash(_dummy_hash())
        if parsed is None:  # pragma: no cover - the dummy hash is always well formed
            return False
    n, r, p, salt, digest = parsed
    candidate = _scrypt(candidate_text, salt, n, r, p)
    return hmac.compare_digest(candidate, digest) and real
