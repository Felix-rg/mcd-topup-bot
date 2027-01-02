"""P5.1 controls operate on temporary files and databases only."""
import asyncio
import io
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from deploy import p5 as probe
from scripts import vps


def test_runtime_digest_excludes_uploads_but_checks_code(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("app/routes.py", "web/index.html", "web/uploads/admin/banner.html",
                 "main.py", "catalog_schema.py", "requirements.txt", "web/script.js"):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("one")
    original = probe.runtime_digest()
    Path("web/uploads/admin/banner.html").unlink()
    Path("web/script.js").unlink()
    assert probe.runtime_digest() == original
    Path("app/routes.py").write_text("two")
    assert probe.runtime_digest() != original


@pytest.mark.parametrize("change", [
    {"status": "unavailable"}, {"limited": True}, {"checkout_enabled": True},
    {"checkout_enabled": None}, {"limited": None}, {},
])
def test_health_requires_explicit_closure(monkeypatch, change):
    body = dict(status="ok", checkout_enabled=False, limited=False)
    body.update(change)
    monkeypatch.setattr(probe, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(body).encode()))
    if change:
        with pytest.raises(SystemExit):
            probe.check_health()
    else:
        probe.check_health()


def test_migration_rejects_open_orders(monkeypatch):
    monkeypatch.setattr(vps, "settings", SimpleNamespace(accepts_orders=True))
    monkeypatch.setattr(vps, "backup", Mock(side_effect=AssertionError))
    for action in (vps.migrate_operations, vps.p5):
        with pytest.raises(SystemExit, match="checkout"):
            asyncio.run(action())


def test_backup_receipt_separates_migration_stages(tmp_path, monkeypatch):
    monkeypatch.setattr(vps, "BACKUPS", tmp_path)
    monkeypatch.setattr(vps, "UPLOAD_ROOT", tmp_path / "media")
    monkeypatch.setattr(vps.vault, "FILE", tmp_path / "accounts.bin")
    monkeypatch.setenv("LIXAFA_CONNECTIONS", "1")

    def fake_pg(*args, **kwargs):
        if "--file" in args:
            Path(args[args.index("--file") + 1]).write_bytes(b"dump")
        return "test"

    monkeypatch.setattr(vps, "pg", fake_pg)
    monkeypatch.setattr(vps, "restore_check", lambda folder, manifest: "scratch")
    before = vps.backup(before_migration=True)
    assert json.loads(before.read_text())["before_migration"] is True
    assert not vps.vault.receipt().exists()
    with pytest.raises(SystemExit, match="setelah migrasi"):
        vps.latest_backup()
    after = vps.backup(operations_schema=True)
    folder, manifest = vps.latest_backup()
    assert folder == after.parent
    assert manifest["operations_schema"] and not manifest["before_migration"]
    assert vps.vault.receipt().read_text() == manifest["restore_verified_at"]


def test_migration_stops_on_failed_restore(monkeypatch):
    monkeypatch.setattr(vps, "settings", SimpleNamespace(accepts_orders=False))
    monkeypatch.setattr(vps, "backup", Mock(side_effect=SystemExit("restore failed")))
    install = AsyncMock()
    monkeypatch.setattr(vps, "install_visitors", install)
    with pytest.raises(SystemExit, match="restore failed"):
        asyncio.run(vps.migrate_operations())
    install.assert_not_called()


async def check_wallet_totals(url):
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TEMP TABLE wallet_accounts(customer_id INT PRIMARY KEY, balance NUMERIC)"))
            await conn.execute(text("CREATE TEMP TABLE wallet_ledger(customer_id INT, entry_type TEXT, amount NUMERIC)"))
            await conn.execute(text("INSERT INTO wallet_accounts VALUES (1,700),(2,0)"))
            await conn.execute(text("INSERT INTO wallet_ledger VALUES (1,'CREDIT',900),(1,'DEBIT',200)"))
            assert await vps.wallet_mismatches(conn) == 0
            await conn.execute(text("INSERT INTO wallet_ledger VALUES (3,'CREDIT',100),(3,'DEBIT',100)"))
            assert await vps.wallet_mismatches(conn) == 1
            await conn.execute(text("INSERT INTO wallet_accounts VALUES (4,NULL),(5,900),(6,0)"))
            await conn.execute(text("INSERT INTO wallet_ledger VALUES (6,'CREDIT',100),(6,'INVALID',100)"))
            assert await vps.wallet_mismatches(conn) == 4
    finally:
        await engine.dispose()


def test_wallet_check_includes_orphans_and_invalid_entries():
    asyncio.run(check_wallet_totals("sqlite+aiosqlite:///:memory:"))


@pytest.mark.parametrize("scenario", ["same", "outdated", "update", "closed_check_failed",
                                      "backup_failed", "bad_build", "bad_health"])
def test_p5_switch_only_after_verification(tmp_path, scenario):
    """Replace Docker with a recorder. No host daemon or VPS access required."""
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "deploy").mkdir()
    for filename in ("deploy/lixafa", "deploy/p5.py", "requirements.txt", "main.py", "catalog_schema.py"):
        shutil.copy2(root / filename, tmp_path / filename)
    git = tmp_path / "git"
    git.write_text('#!/bin/sh\ncase "$1" in diff) exit 0;; rev-parse) echo local;; *) exit 2;; esac\n')
    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/sh
set -eu
echo "$*" >> trace
case "$*" in
  *"exec -T app python - live")
    test "$SCENARIO" != closed_check_failed || exit 1
    if test "$SCENARIO" = same || test -f active; then
      if test "$SCENARIO" = bad_health; then exit 1; fi
      python3 -
    else
      echo old
    fi ;;
  *"ps -q app") echo web ;;
  "inspect --format {{.Image}} web") echo sha256:previous ;;
  *"build ops"|*"build app") exit 0 ;;
  *"run --rm -T --no-deps ops p5") test "$SCENARIO" != backup_failed ;;
  *"up -d --no-deps --no-build --wait app")
    if ! test -f rollback; then
      touch active
      test "$SCENARIO" != bad_build
    fi ;;
  "image tag sha256:previous lixafa-web:local") rm -f active; touch rollback ;;
  *) exit 2 ;;
esac
""")
    git.chmod(0o755)
    docker.chmod(0o755)
    result = subprocess.run(["sh", "deploy/lixafa", "p5", *([] if scenario == "outdated" else ["--update"])],
                            cwd=tmp_path, capture_output=True, text=True,
                            env=dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
                                     SCENARIO=scenario))
    trace = (tmp_path / "trace").read_text()
    passed = scenario in {"same", "update"}
    assert (result.returncode == 0) == passed, result.stderr
    assert ("P5.1 lulus" in result.stdout) == passed
    assert ("ops p5" in trace) == (scenario not in {"closed_check_failed", "outdated"})
    assert ("up -d" in trace) == (scenario in {"update", "bad_build", "bad_health"})
    assert (tmp_path / "rollback").exists() == (scenario in {"bad_build", "bad_health"})
    assert (tmp_path / "active").exists() == (scenario == "update")
