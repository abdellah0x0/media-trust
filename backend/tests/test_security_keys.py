from app.services.keys import load_or_create_keys
from cryptography.hazmat.primitives import serialization


def test_signing_and_watermark_keys_are_distinct_and_persistent(tmp_path):
    first = load_or_create_keys(str(tmp_path))
    second = load_or_create_keys(str(tmp_path))
    private_bytes = first.signing_key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    assert first.watermark_key != private_bytes
    assert first.watermark_key == second.watermark_key
    message = b"manifest"
    signature = first.signing_key.sign(message)
    second.signing_key.public_key().verify(signature, message)
