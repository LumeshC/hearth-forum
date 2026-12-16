"""Public-key digital signatures for Reddit posts (Bonus).

Uses ECDSA over P-256 (SECP256R1) with SHA-256 via the standard
`cryptography` library. Also accepts RSA-2048+ public keys on verification.
"""

import base64
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa


def generate_keypair():
    """Generate an ECDSA P-256 keypair and return (private_pem, public_pem)."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return private_pem, public_pem


def validate_public_key_pem(public_key_pem):
    """Validate that a PEM string is a supported EC (P-256) or RSA (>=2048) public key."""
    if not isinstance(public_key_pem, str) or not public_key_pem.strip():
        raise ValueError("public_key must be a non-empty PEM string")
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    except Exception as exc:
        raise ValueError("invalid PEM public key: {0}".format(exc))
    if isinstance(key, ec.EllipticCurvePublicKey):
        if key.curve.key_size < 256:
            raise ValueError("elliptic curve key must be at least 256 bits")
        return key
    if isinstance(key, rsa.RSAPublicKey):
        if key.key_size < 2048:
            raise ValueError("RSA public key must be at least 2048 bits")
        return key
    raise ValueError("unsupported public key type (use EC P-256 or RSA-2048)")


def canonical_post_payload(subreddit, title, body, repost_of=None):
    """Deterministic UTF-8 bytes representing a post for signing/verification."""
    obj = {
        "subreddit": subreddit.strip().lower(),
        "title": title.strip(),
        "body": body.strip(),
        "repost_of": repost_of,
    }
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_post(private_key_pem, subreddit, title, body, repost_of=None):
    """Sign a post's canonical payload and return a base64 signature string."""
    private_key = serialization.load_pem_private_key(
        private_key_pem.encode("utf-8"), password=None
    )
    payload = canonical_post_payload(subreddit, title, body, repost_of=repost_of)
    if isinstance(private_key, ec.EllipticCurvePrivateKey):
        sig = private_key.sign(payload, ec.ECDSA(hashes.SHA256()))
    elif isinstance(private_key, rsa.RSAPrivateKey):
        sig = private_key.sign(
            payload,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            hashes.SHA256(),
        )
    else:
        raise ValueError("unsupported private key type")
    return base64.b64encode(sig).decode("ascii")


def verify_post(public_key_pem, signature_b64, subreddit, title, body, repost_of=None):
    """Verify a post's base64 signature against the author's public key."""
    if not public_key_pem or not signature_b64:
        return False
    try:
        public_key = validate_public_key_pem(public_key_pem)
        sig = base64.b64decode(signature_b64.encode("ascii"), validate=True)
    except Exception:
        return False
    payload = canonical_post_payload(subreddit, title, body, repost_of=repost_of)
    try:
        if isinstance(public_key, ec.EllipticCurvePublicKey):
            public_key.verify(sig, payload, ec.ECDSA(hashes.SHA256()))
        elif isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(
                sig,
                payload,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH,
                ),
                hashes.SHA256(),
            )
        else:
            return False
        return True
    except InvalidSignature:
        return False
