import base64
from pathlib import Path
import secrets

import httpx

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

# Cles publiques acceptees a la verification. Jamais lues depuis la base de donnees.
_trusted: frozenset[bytes] = frozenset()


def is_trusted(public_key: bytes) -> bool:
    return public_key in _trusted


def _raw(public_key: Ed25519PublicKey) -> bytes:
    return public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _decode_list(value: str) -> set[bytes]:
    return {base64.b64decode(item.strip(), validate=True) for item in value.split(",") if item.strip()}


def _trust(keys: set[bytes], extra: str, revoked: str) -> None:
    global _trusted
    _trusted = frozenset((keys | _decode_list(extra)) - _decode_list(revoked))


class VaultSigner:
    """Signe avec Vault transit : la cle privee ne quitte jamais Vault."""

    def __init__(self, client: httpx.Client, name: str):
        self.client, self.name = client, name
        response = client.get(f"/v1/transit/keys/{name}")
        response.raise_for_status()
        data = response.json()["data"]
        if data["type"] != "ed25519":
            raise RuntimeError("La cle Vault doit etre de type ed25519")
        self.version = data["latest_version"]
        self.public_keys = {int(v): base64.b64decode(item["public_key"]) for v, item in data["keys"].items()}

    def sign(self, message: bytes) -> bytes:
        response = self.client.post(f"/v1/transit/sign/{self.name}", json={
            "input": base64.b64encode(message).decode("ascii"), "key_version": self.version})
        response.raise_for_status()
        return base64.b64decode(response.json()["data"]["signature"].split(":", 2)[2])

    def public_key(self) -> Ed25519PublicKey:
        return Ed25519PublicKey.from_public_bytes(self.public_keys[self.version])


class SecurityKeys:
    """Persistent, separate Ed25519 and DCT-watermark secrets outside source code."""

    def __init__(self, signing_key: Ed25519PrivateKey | VaultSigner, watermark_key: bytes):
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
    _trust({_raw(signing_key.public_key())}, "", "")
    return SecurityKeys(signing_key, watermark_key)


def load_vault_keys(client: httpx.Client, transit_key: str, watermark_path: str) -> SecurityKeys:
    signer = VaultSigner(client, transit_key)
    response = client.get(f"/v1/secret/data/{watermark_path}")
    response.raise_for_status()
    watermark_key = base64.b64decode(response.json()["data"]["data"]["key"], validate=True)
    if len(watermark_key) != 32:
        raise RuntimeError("La cle de tatouage DCT doit contenir 32 octets")
    return SecurityKeys(signer, watermark_key)


def load_keys(settings) -> SecurityKeys:
    if settings.key_backend == "local":
        keys = load_or_create_keys(settings.key_storage_root)
        own = {_raw(keys.signing_key.public_key())}
    elif settings.key_backend == "vault":
        token = Path(settings.vault_token_file).read_text().strip()
        client = httpx.Client(base_url=settings.vault_addr, headers={"X-Vault-Token": token}, timeout=10)
        keys = load_vault_keys(client, settings.vault_transit_key, settings.vault_watermark_path)
        own = set(keys.signing_key.public_keys.values())
    else:
        raise RuntimeError("KEY_BACKEND doit valoir 'local' ou 'vault'")
    _trust(own, settings.trusted_public_keys, settings.revoked_public_keys)
    return keys
