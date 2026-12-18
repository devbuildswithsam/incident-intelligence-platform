"""Password hashing with scrypt, from Python's standard library (ADR 0017).

We never store a password, only a *hash*: a one-way fingerprint. To check a
login we hash the typed password the same way and compare.

- **Salt:** 16 random bytes per password, stored with the hash, so two users
  with the same password get different hashes and precomputed tables are useless.
- **scrypt** is deliberately slow and memory-hungry (N=2^14, r=8: about 16 MB
  and tens of milliseconds per check), which makes guessing millions of
  passwords from a stolen database expensive.
- The parameters are stored in the hash, so they can be raised later and old
  hashes still verify.

Stored format: ``scrypt$<N>$<r>$<p>$<salt, base64>$<hash, base64>``
"""

import base64
import hashlib
import hmac
import secrets

N, R, P = 2**14, 8, 1
KEY_LENGTH = 32
MIN_LENGTH = 12
MAX_LENGTH = 256  # bcrypt-style limits aren't needed for scrypt, but huge inputs waste CPU

# A hash nobody's password matches, checked when the email is unknown, so a
# login takes the same time whether or not the account exists.
_DUMMY_HASH: str | None = None


def check_strength(password: str) -> str | None:
    """A reason the password is too weak, or None when it's acceptable."""
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if len(set(password)) < 4:
        return "Use more different characters."
    return None


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=N, r=R, p=P, dklen=KEY_LENGTH, maxmem=64 * 2**20
    )
    return f"scrypt${N}${R}${P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str) -> bool:
    """True when `password` matches `stored`. Malformed hashes never match."""
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(key)
        actual = hashlib.scrypt(
            password[:MAX_LENGTH].encode("utf-8"),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
            maxmem=64 * 2**20,
        )
    except (ValueError, TypeError):
        return False
    # compare_digest takes the same time wherever the bytes differ.
    return hmac.compare_digest(actual, expected)


def waste_time_like_a_check(password: str) -> None:
    """Do the work of one check against a hash nobody has (unknown email)."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    verify_password(password, _DUMMY_HASH)
