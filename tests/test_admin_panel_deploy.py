"""Simulate the switch without invoking Compose, DNS or external HTTPS."""
import runpy
import socket
import subprocess
import time
from pathlib import Path
import os

import pytest
import yaml


def test_proxy_check_is_isolated():
    config = Path(__file__).resolve().parents[1] / "compose.yaml"
    services = yaml.safe_load(config.read_text())["services"]
    check, live = services["proxy-check"], services["proxy"]
    assert check["network_mode"] == "none"
    assert not {"networks", "ports", "depends_on"} & check.keys()
    assert check["command"][:2] == ["caddy", "validate"]
    assert check["image"] == live["image"]
    assert check["environment"] == live["environment"]
    assert check["volumes"] == live["volumes"][:2]
    assert all(mount.endswith(":ro") for mount in check["volumes"])
    assert live["networks"]["edge"]["ipv4_address"] == "172.29.86.2"


@pytest.mark.parametrize("failure", ["dns", "validation", "certificate", "login", "public", None])
def test_panel_switch(tmp_path, monkeypatch, failure):
    script = Path(__file__).resolve().parents[1] / "deploy" / "panel.py"
    monkeypatch.chdir(tmp_path)
    env = Path(".env.vps")
    original = "LIXAFA_HOST=shop.test\nOTHER=value\n"
    env.write_text(original)
    monkeypatch.setattr(socket, "gethostbyname_ex", lambda host: (host, [], [] if failure=="dns" else ["127.0.0.1"]))
    monkeypatch.setattr(time, "sleep", lambda _: None)
    validated = False
    def fake(cmd, **kwargs):
        nonlocal validated
        if cmd[0] == "curl":
            codes = {"https://panel.shop.test/panel-ready":"204", "https://panel.shop.test/admin":"200",
                     "https://panel.shop.test/admin-dashboard":"303", "https://shop.test/admin":"404",
                     "https://shop.test/health":"200"}
            code = codes[cmd[-1]]
            if (failure, code) in (("certificate","204"),("login","303"),("public","404")):
                code = "500"
            return subprocess.CompletedProcess(cmd, 0, stdout=code)
        assert cmd[:2] == ["docker", "compose"]
        if "run" in cmd:
            assert "proxy" not in cmd
            if cmd[-1] == "proxy-check":
                assert kwargs["env"]["LIXAFA_PROXY_CONFIG"] == "PanelCaddyfile"
                if failure == "validation":
                    raise subprocess.CalledProcessError(1, cmd)
                validated = True
        if "up" in cmd:
            assert validated
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(subprocess, "run", fake)
    old = os.umask(0o077)
    try:
        if failure:
            with pytest.raises(SystemExit):
                runpy.run_path(str(script))
            assert env.read_text() == original
        else:
            runpy.run_path(str(script))
            runpy.run_path(str(script))
            assert env.read_text().count("LIXAFA_ADMIN_PANEL=true") == 1
            assert env.read_text().startswith(original)
    finally:
        os.umask(old)
