"""Generate private configuration on the target host only. Never overwrite a deployment."""
import os
from pathlib import Path
import re
import secrets
import sys

root = Path(__file__).resolve().parents[1]
host = sys.argv[1].lower().strip() if len(sys.argv) == 2 else ""
if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host):
    sys.exit("Gunakan nama domain tanpa https atau path")
if any((root / path).exists() for path in (".env.vps", ".env.store")):
    sys.exit("Konfigurasi sudah ada. Tidak ada perubahan.")
os.umask(0o077)
with (root / ".env.vps").open("x") as private:
    print(f"LIXAFA_HOST={host}", file=private)
    for key in ("POSTGRES_PASSWORD", "LIXAFA_PASSWORD", "SECRET_KEY", "JWT_SECRET_KEY"):
        print(f"{key}={secrets.token_hex(32)}", file=private)
with (root / ".env.store").open("x") as store:
    store.write((root / "deploy/store.example").read_text())
print("Konfigurasi tersimpan di .env.vps dan .env.store. Checkout masih tertutup.")
