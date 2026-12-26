from pathlib import Path
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class SecurityKeys:
    """Persistent, separate Ed25519 and DCT-watermark secrets outside source code."""

    def __init__(self, signing_key: Ed25519PrivateKey, watermark_key: bytes):
        self.signing_key = signing_key
        self.watermark_key = watermark_key


def _load_or_create(path: Path, make_bytes) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with path.open("xb") as stream:
            stream.write(make_bytes())
            stream.flush()
    except FileExistsError:
        pass
    try:
        path.chmod(0o600)
    except OSError:
        # Windows ACLs are managed by the host; Linux containers enforce 0600.
        pass
    data = path.read_bytes()
    if not data:
        raise RuntimeError(f"Le fichier de clé {path} est vide")
    return data


def load_or_create_keys(root: str) -> SecurityKeys:
    directory = Path(root).resolve()
    private_pem = _load_or_create(
        directory / "signing-ed25519.pem",
        lambda: Ed25519PrivateKey.generate().private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
    )
    signing_key = serialization.load_pem_private_key(private_pem, password=None)
    if not isinstance(signing_key, Ed25519PrivateKey):
        raise RuntimeError("La clé de signature doit être Ed25519")
    watermark_key = _load_or_create(directory / "watermark-dct.key", lambda: secrets.token_bytes(32))
    if len(watermark_key) != 32:
        raise RuntimeError("La clé de tatouage DCT doit contenir 32 octets")
    return SecurityKeys(signing_key, watermark_key)
