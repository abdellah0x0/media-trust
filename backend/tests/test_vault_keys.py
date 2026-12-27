import base64
import json

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.keys import is_trusted, load_or_create_keys, load_vault_keys


def b64(value: bytes) -> str:
    return base64.b64encode(value).decode()


def test_vault_signs_without_exposing_private_key():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def vault(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/transit/keys/app-signature":
            data = {"type": "ed25519", "latest_version": 1, "keys": {"1": {"public_key": b64(public)}}}
        elif path == "/v1/transit/sign/app-signature":
            message = base64.b64decode(json.loads(request.content)["input"])
            data = {"signature": "vault:v1:" + b64(private.sign(message))}
        else:
            data = {"data": {"key": b64(b"w" * 32)}}
        return httpx.Response(200, json={"data": data})

    client = httpx.Client(base_url="http://vault", transport=httpx.MockTransport(vault))
    keys = load_vault_keys(client, "app-signature", "media-trust/watermark")
    keys.signing_key.public_key().verify(keys.signing_key.sign(b"manifest"), b"manifest")
    assert keys.watermark_key == b"w" * 32


def test_unknown_public_key_is_not_trusted(tmp_path):
    load_or_create_keys(str(tmp_path))
    attacker = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    assert not is_trusted(attacker)
