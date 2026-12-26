"""Owner-managed records. A custom URL is metadata, never an outbound destination."""
import re
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException

from app.core.connections import FIELDS
from app.services.api_builder import validate

KINDS = {"tripay": "payment", "dana": "payment", "digiflazz": "supplier"}
ACTIONS = ("create_profile", "edit_profile", "delete_profile", "use_profile", "test_profile", "detach_profile")


def public_profiles(state):
    return [
        dict(id=key, sandbox=p.get("sandbox",False), name=p["name"], kind=p["kind"], adapter=p["adapter"], url=p["url"],
             keys=list(p["fields"]), plans=p.get("plans", {}), active=key in state.get("selected", {}).values())
        for key, p in state.get("profiles", {}).items()
    ]


def modify(snapshot, data):
    profiles = snapshot["profiles"] = dict(snapshot.get("profiles", {}))
    action, key = data["action"], data.get("id")
    creating = action == "create_profile"
    if creating:
        key = uuid4().hex
    elif not isinstance(key, str) or key not in profiles:
        raise HTTPException(404, "Profil tidak ditemukan.")
    old = profiles.get(key, {})
    active = key in snapshot.get("selected", {}).values()
    if action in ("use_profile", "test_profile", "detach_profile"):
        if old["adapter"] not in FIELDS:
            raise HTTPException(409, "Belum ada konektor untuk layanan ini.")
        if action == "detach_profile" and not active:
            raise HTTPException(409, "Akun ini tidak sedang dipakai.")
        return key, old
    if active:
        raise HTTPException(409, "Lepas akun sebelum mengedit atau menghapusnya.")
    if action == "delete_profile":
        del profiles[key]
        return key, old
    if action not in ("edit_profile", "create_profile"):
        raise HTTPException(400, "Tindakan tidak tersedia.")
    kind, adapter = data.get("kind"), data.get("adapter")
    if kind not in ("supplier", "payment") or not isinstance(adapter, str) or (
        adapter != "custom" and KINDS.get(adapter) != kind
    ):
        raise HTTPException(400, "Pilih konektor sesuai jenis layanan.")
    if not creating and (kind, adapter) != (old["kind"], old["adapter"]):
        raise HTTPException(409, "Buat profil baru untuk konektor berbeda.")
    sandbox = data.get("sandbox",old.get("sandbox",False))
    if type(sandbox) is not bool or (sandbox and (kind,adapter)!=("payment","custom")):
        raise HTTPException(400,"Sandbox profil khusus gateway custom.")
    if not creating and sandbox != old.get("sandbox",False):
        raise HTTPException(409,"Buat profil terpisah untuk sandbox.")
    name, url = data.get("name"), data.get("url", "")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
        raise HTTPException(400, "Isi nama profil, maksimal 80 karakter.")
    if any(i != key and p["kind"] == kind and p["name"].casefold() == name.strip().casefold()
           for i, p in profiles.items()):
        raise HTTPException(409, "Nama sudah dipakai. Tambahkan pembeda akun.")
    if not isinstance(url, str) or len(url) > 500 or (url and adapter != "custom"):
        raise HTTPException(400, "URL tidak sesuai konektor.")
    if sandbox and (not url or (not creating and old["url"] != url)):
        raise HTTPException(400,"Isi URL sandbox. Buat profil baru untuk mengganti alamat.")
    if url:
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                    or parsed.query or parsed.fragment or not url.isprintable() or " " in url or "\\" in url):
                raise ValueError
            _ = parsed.port
        except ValueError:
            raise HTTPException(400, "Gunakan URL HTTPS tanpa kredensial, parameter, atau fragmen.") from None
    fields = data.get("fields")
    if not isinstance(fields, dict) or len(fields) > 20:
        raise HTTPException(400, "Periksa kolom kredensial.")
    if adapter != "custom" and set(fields) != set(FIELDS[adapter]):
        raise HTTPException(400, "Lengkapi kolom konektor.")
    values = {}
    for k, v in fields.items():
        if (not isinstance(k, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,49}", k)
                or not isinstance(v, str) or len(v) > 12000):
            raise HTTPException(400, "Gunakan nama kolom sederhana seperti api_key.")
        value = v.strip() or old.get("fields", {}).get(k)
        if not value:
            raise HTTPException(400, "Isi nilai untuk setiap kolom baru.")
        values[k] = value
    plans = validate(data.get("plans", old.get("plans", {})), kind, values)
    if plans and (adapter != "custom" or not url):
        raise HTTPException(400, "Isi URL dasar HTTPS untuk menggunakan builder.")
    profiles[key] = dict(sandbox=sandbox, plans=plans, name=name.strip(), kind=kind, adapter=adapter, url=url, fields=values)
    return key, profiles[key]
