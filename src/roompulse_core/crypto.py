"""Ed25519 artifact signing and verification."""

from __future__ import annotations

import base64

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey

from .artifacts import ArtifactContent, ArtifactSignature


def generate_keypair() -> tuple[str, str]:
    """Return `(secret_key_b64, public_key_b64)` for local development/testing."""
    key = SigningKey.generate()
    return (
        base64.b64encode(bytes(key)).decode("ascii"),
        base64.b64encode(bytes(key.verify_key)).decode("ascii"),
    )


def public_key_from_secret(secret_key_b64: str) -> str:
    key = SigningKey(base64.b64decode(secret_key_b64, validate=True))
    return base64.b64encode(bytes(key.verify_key)).decode("ascii")


def sign_content(content: ArtifactContent, secret_key_b64: str) -> ArtifactSignature:
    key = SigningKey(base64.b64decode(secret_key_b64, validate=True))
    public_b64 = base64.b64encode(bytes(key.verify_key)).decode("ascii")
    if public_b64 != content.publisher_pubkey:
        raise ValueError("secret key does not match artifact publisher_pubkey")
    signed = key.sign(content.canonical_bytes())
    return ArtifactSignature(
        signer_pubkey=public_b64,
        signature=base64.b64encode(signed.signature).decode("ascii"),
    )


def verify_content_signature(content: ArtifactContent, signature: ArtifactSignature) -> bool:
    if signature.signer_pubkey != content.publisher_pubkey:
        return False
    try:
        verify_key = VerifyKey(base64.b64decode(signature.signer_pubkey, validate=True))
        verify_key.verify(
            content.canonical_bytes(), base64.b64decode(signature.signature, validate=True)
        )
        return True
    except (BadSignatureError, ValueError):
        return False
