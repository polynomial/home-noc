import json
import os
import subprocess
import time

import pytest

from homenoc.backup import Backup, clean_routeros, clean_tplink
from homenoc.redact import MARK, redact
from homenoc.ssh import DeviceError


def log(b):
    return b.git("log", "--format=%s").splitlines()


def test_commits_only_real_changes(house):
    inv, world = house
    b = Backup(inv)
    assert {r.state for r in b.run()} == {"changed"}
    time.sleep(1.1)         # the export's timestamp line now differs
    assert {r.state for r in b.run()} == {"unchanged"}
    assert len(log(b)) == 2
    world.extra_export = "/ip service\nset telnet disabled=yes\n"
    assert [r.device for r in b.run() if r.state == "changed"] == ["gateway"]
    assert log(b)[0] == "Backup: gateway"


def test_picks_up_a_file_that_was_written_but_never_added(house):
    b = Backup(house[0])
    b.run()
    export = b.dir / "gateway" / "export.rsc"
    good = export.read_text()
    export.write_text(good + "# older\n")
    b.git("commit", "-qam", "the state before")
    export.write_text(good)
    assert {r.state for r in b.run()} == {"unchanged"}
    assert b.git("show", "HEAD:gateway/export.rsc") == good


def test_secrets_stay_out_of_git(house):
    b = Backup(house[0])
    b.run()
    history = subprocess.run(["git", "-C", b.dir, "log", "-p", "--all"], capture_output=True, text=True, check=True).stdout
    assert MARK in history
    for secret in ("not-a-real-password", "not-a-real-hash", "not-really-public"):
        assert secret not in history
    assert ".unf" not in history
    blob = next((b.dir / "blobs").rglob("*.unf"))
    assert os.stat(blob).st_mode & 0o077 == 0


def test_a_failed_push_is_retried_even_if_nothing_changed(house, tmp_path):
    inv, _ = house
    inv.backup["push"] = True
    b = Backup(inv)
    with pytest.raises(RuntimeError, match="git push"):
        b.run()                                     # no remote yet
    assert b.stale(1) == []                         # the local copies are good, and recorded as such
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True)
    b.git("remote", "add", "origin", str(remote))
    b.git("config", "push.autoSetupRemote", "true")
    assert {r.state for r in b.run()} == {"unchanged"}
    pushed = subprocess.run(["git", "-C", remote, "rev-parse", "main"], capture_output=True, text=True, check=True).stdout
    assert pushed == b.git("rev-parse", "HEAD")


def test_one_dead_device_does_not_stop_the_rest(house):
    inv, world = house
    b = Backup(inv)
    b.run()
    before = (b.dir / "gateway/export.rsc").read_text()
    world.down.add("gateway")
    results = {r.device: r.state for r in b.run()}
    assert results.pop("gateway") == "failed" and "failed" not in results.values()
    assert (b.dir / "gateway/export.rsc").read_text() == before
    assert json.loads((b.dir / "status.json").read_text())["gateway"]["error"]


def test_refuses_a_file_that_suddenly_halves(house):
    b = Backup(house[0])
    b.prepare()
    b._write_text("gateway", "export.rsc", "x" * 1000)
    with pytest.raises(DeviceError, match="--force"):
        b._write_text("gateway", "export.rsc", "x" * 400)
    assert Backup(house[0], force=True)._write_text("gateway", "export.rsc", "x" * 400).state == "changed"


def test_stale(house):
    b = Backup(house[0])
    assert len(b.stale(1)) == 5
    b.run()
    assert b.stale(1) == []
    status = json.loads((b.dir / "status.json").read_text())
    status["mon"]["last_success"] -= 3 * 86400
    (b.dir / "status.json").write_text(json.dumps(status))
    assert [name for name, _ in b.stale(2)] == ["mon"]


def test_truncated_exports_are_refused():
    with pytest.raises(DeviceError):
        clean_routeros("# 2026-01-01 00:00:00 by RouterOS 7.20\n")
    with pytest.raises(DeviceError, match="end"):
        clean_tplink("vlan 10\n#\ninterface gigabitEthernet 1/0/1\n")


@pytest.mark.parametrize(("text", "secret"), [
    ('add name=x password="with \\"quotes\\" in" service=l2tp', "quotes"),
    ("set wpa2-pre-shared-key=hunter22 mode=dynamic", "hunter22"),
    ("/interface wireguard\nadd private-key=\"abc123=\" name=wg", "abc123="),
    ("user name admin privilege admin secret 5 $1$abcdef", "$1$abcdef"),
    ('  networks."x".psk = "hunter22";', "hunter22"),
    ("SMTP_PASSWORD=hunter22", "hunter22"),
    ("API_KEY_PROD=hunter22", "hunter22"),
    ("url = https://me:hunter22@example.com/", "hunter22"),
    ("/snmp community\nadd addresses=10.20.0.10/32 name=hunter22\n/snmp\nset enabled=yes", "hunter22"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----\nhunter22\n-----END OPENSSH PRIVATE KEY-----", "hunter22"),
    ('password = "hunter22";\nExecStart = "ftp --login me hunter22";', "hunter22"),
])
def test_redaction(text, secret):
    assert secret not in redact(text)
    assert MARK in redact(text)


@pytest.mark.parametrize("text", [
    "PASV_PASSIVE_PORTS=2000", "set allow-remote-requests=yes", 'passwordFile = config.age.secrets.x.path;', "bypass=yes",
    "/snmp community\n/interface vlan\nadd name=lan vlan-id=10",
])
def test_redaction_leaves_settings_alone(text):
    assert redact(text) == text
