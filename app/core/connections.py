"""One encrypted snapshot shared by the single VPS worker and VPS operations."""
import asyncio
import base64
import json
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

FIELDS = {
    "tripay": ("tripay_merchant_code", "tripay_api_key", "tripay_private_key"),
    "digiflazz": ("digiflazz_username", "digiflazz_api_key", "digiflazz_webhook_secret"),
    "dana": ("dana_merchant_id", "dana_store_id", "dana_partner_id", "dana_channel_id", "dana_private_key"),
}
FILE = Path("/srv/connections/accounts.bin")
lock = asyncio.Lock()
orders = 0
state = {"revision": 0, "accounts": {}, "paused": False}


def receipt():
    return FILE.parent / "last-backup"


def cipher(secret):
    if len(secret.strip()) < 32:
        raise ValueError("Kunci server belum lengkap")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=b"lixafa/provider-accounts/v1").derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def load(secret):
    try:
        raw = FILE.read_bytes()
    except FileNotFoundError:
        return {"revision": 0, "accounts": {}, "paused": False}
    return json.loads(cipher(secret).decrypt(raw))


def save(secret, data):
    raw = cipher(secret).encrypt(json.dumps(data).encode())
    with tempfile.NamedTemporaryFile(dir=FILE.parent, delete=False) as f:
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, FILE)
        finally:
            Path(f.name).unlink(missing_ok=True)


def apply(settings, data):
    for provider, values in data["accounts"].items():
        for name in FIELDS[provider]:
            value = values[name] if values else ""
            setattr(settings, name, SecretStr(value) if name == "dana_private_key" else value)
    state.update(data)


def initialize(settings):
    if settings.is_production and os.getenv("LIXAFA_CONNECTIONS") == "1":
        apply(settings, load(settings.secret_key))


def status(settings):
    return dict(revision=state["revision"], paused=state["paused"],
                checkout=settings.checkout_enabled,
                enabled=settings.is_production and os.getenv("LIXAFA_CONNECTIONS") == "1",
                sources={key: ("server" if key not in state["accounts"] else
                         "dashboard" if state["accounts"][key] else "off") for key in FIELDS})
