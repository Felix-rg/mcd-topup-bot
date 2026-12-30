"""Switch a configured VPS only after its dedicated panel has working HTTPS."""
import os
from pathlib import Path
import re
import socket
import subprocess
import time

compose = ["docker", "compose", "--env-file", ".env.vps"]
env = Path(".env.vps")
original = env.read_text()
match = re.search(r"^LIXAFA_HOST=([a-z0-9.-]+)$", original, re.M)
if not match:
    raise SystemExit("Periksa LIXAFA_HOST di .env.vps.")
shop = match[1]
host = "panel." + shop
try:
    if not set(socket.gethostbyname_ex(host)[2]) & set(socket.gethostbyname_ex(shop)[2]):
        raise SystemExit(f"Arahkan {host} ke VPS toko dahulu.")
except socket.gaierror:
    raise SystemExit(f"DNS {host} belum siap. Akses admin lama tetap berlaku.") from None

def run(*args, **kwargs):
    subprocess.run([*compose, *args], check=True, **kwargs)

def probe(path, code, domain=host):
    result = subprocess.run(["curl", "--silent", "--max-time", "5", "--output", "/dev/null",
                             "--write-out", "%{http_code}", "https://" + domain + path],
                            capture_output=True, text=True)
    return result.returncode == 0 and result.stdout == code

def write(content):
    with Path(".env.vps.panel-new").open("x") as out:
        out.write(content)
    os.replace(".env.vps.panel-new", env)

os.umask(0o077)
run("--profile", "maintenance", "run", "--rm", "-T", "ops", "check")
proxy = dict(os.environ, LIXAFA_PROXY_CONFIG="PanelCaddyfile")
try:
    run("--profile", "maintenance", "run", "--rm", "--no-deps", "-T", "proxy-check", env=proxy)
except subprocess.CalledProcessError:
    raise SystemExit("Validasi Caddy gagal. Proxy aktif belum diubah. Periksa pesan di atas.") from None
try:
    run("up", "-d", "--no-deps", "--wait", "proxy", env=proxy)
    for _ in range(30):
        if probe("/panel-ready", "204"):
            break
        time.sleep(2)
    else:
        raise SystemExit("HTTPS panel belum siap. Periksa DNS dan log proxy.")
    updated = re.sub(r"^LIXAFA_(ADMIN_PANEL|PROXY_CONFIG)=.*\n?", "", original, flags=re.M)
    write(updated.rstrip() + "\nLIXAFA_PROXY_CONFIG=PanelCaddyfile\nLIXAFA_ADMIN_PANEL=true\n")
    run("up", "-d", "--no-deps", "--wait", "app")
    if (not probe("/admin", "200") or not probe("/admin-dashboard", "303")
            or not probe("/admin", "404", shop) or not probe("/health", "200", shop)):
        raise SystemExit("Pemeriksaan login gagal.")
except (Exception, SystemExit, KeyboardInterrupt):
    if env.read_text() != original:
        write(original)
        run("up", "-d", "--no-deps", "--wait", "app")
    run("up", "-d", "--no-deps", "--wait", "proxy")
    raise
print(f"Akses admin siap di https://{host}/")
