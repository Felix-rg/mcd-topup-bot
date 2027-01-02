"""Fingerprint the same application sources on the host and in the live container."""
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen


def runtime_digest():
    files = [Path("main.py"), Path("catalog_schema.py"), Path("requirements.txt")]
    files.extend(Path("app").rglob("*.py"))
    files.extend(p for p in Path("web").rglob("*") if p.suffix in {".js", ".css", ".html"}
                 and p != Path("web/script.js") and "uploads" not in p.parts)
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def check_health():
    with urlopen("http://127.0.0.1:8000/health", timeout=7) as response:
        data = json.load(response)
    if (data.get("status") != "ok" or data.get("checkout_enabled") is not False
            or data.get("limited") is not False):
        raise SystemExit("Periksa kesehatan app dan jeda checkout termasuk akses terbatas.")


if __name__ == "__main__":
    if sys.argv[1:] == ["live"]:
        check_health()
    print(runtime_digest())
