"""Ephemeral credentials shared by the tests in a single pytest process."""

import secrets
from functools import cache

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

TEST_SIGNING_KEY = secrets.token_hex(32)


@cache
def private_key_pem() -> str:
    """Return a valid multiline PKCS#8 key without a trailing line break."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii").rstrip("\n")
