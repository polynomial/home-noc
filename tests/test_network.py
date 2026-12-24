import json
import xml.etree.ElementTree as ET

import pytest

from homenoc import checks, cli, netmap, topology
from homenoc.demo.switch import FakeSwitch
from homenoc.devices import routeros, tplink
from homenoc.inventory import Host
from homenoc.services import exporter
from homenoc.ssh import DeviceError


def path(inv, what):
    return topology.find(topology.snapshot(inv), what)[0].path


def test_traces_through_two_switches(house):
    inv, _ = house
    assert path(inv, "printer") == [("gateway", "ether2"), ("core-switch", "Gi1/0/8"), ("loft-switch", "Gi1/0/2")]
    assert path(inv, "10.20.0.20") == [("gateway", "ether2"), ("core-switch", "Gi1/0/3")]
    assert path(inv, "00-00-5E-00-53-10") == [("gateway", "ether3")]


def test_a_dead_switch_is_a_warning(house, monkeypatch):
    inv, _ = house
    monkeypatch.setenv("NOC_SWITCH_PASSWORD", "wrong")
    snap = topology.snapshot(inv)
    assert len(snap.warnings) == 2 and "login refused" in snap.warnings[0]
    assert topology.find(snap, "printer")[0].path == [("gateway", "ether2")]


def test_map_is_valid_svg_with_every_device(house):
    inv, _ = house
    svg = netmap.render(topology.snapshot(inv), "A & B <house>")
    ET.fromstring(svg)
    for h in inv.devices:
        assert not h.monitor or h.name in svg


def test_checks_pass_then_notice_trouble(house):
    inv, world = house
    assert all(c.ok for c in checks.run(inv))
    world.looped, world.is_root = 3, False
    world.down.add("core-switch")
    assert {c.name for c in checks.run(inv) if not c.ok} == {"switching loops", "spanning tree root", "ping core-switch"}
    world.down.add("gateway")
    assert "router DNS" not in {c.name for c in checks.run(inv) if not c.ok}      # DNS is asked separately


def test_switch_client_pages_and_strips_noise(house):
    text = tplink.running_config(house[0].switches[0])
    assert "Press any key" not in text and "\x08" not in text
    assert text.rstrip().endswith("end")


def test_truncated_config_is_refused(monkeypatch):
    from homenoc.backup import clean_tplink
    fake = FakeSwitch("sw", [], truncate=True)
    monkeypatch.setenv("PW", "demo-password")
    monkeypatch.setattr(tplink, "connect", tplink.socket.create_connection)
    host = Host("sw", "127.0.0.1", port=fake.port, password_env="PW")
    with pytest.raises(DeviceError):
        clean_tplink(tplink.running_config(host))


def test_routeros_durations():
    assert routeros.duration("1970-02-07 11:04:18") == "37d 11h 4m"
    assert routeros.duration("05:12:09") == "05:12:09"


def test_talkers():
    rows = [
        {"src-address": "10.20.0.31", "orig-bytes": 10, "repl-bytes": 1000},
        {"src-address": "10.20.0.31:5000", "orig-bytes": 5, "repl-bytes": 1},
        {"src-address": "10.20.0.99", "orig-bytes": 1, "repl-bytes": 2},
        {"src-address": "198.51.100.7", "orig-bytes": 10**9, "repl-bytes": 0},
        {"src-address": "fe80::1", "orig-bytes": 1, "repl-bytes": 0},
    ]
    assert exporter.talkers(rows, {"10.20.0.31": "workstation"})[:2] == [("workstation", 15, 1001, 2), ("10.20.0.99", 1, 2, 1)]


def test_exporter_format():
    text = exporter.render([('a "b"', 1, 2, 3)], True, {"mon": {"last_success": 5, "error": None}, "new": {"error": "x"}})
    assert 'noc_client_sent_bytes{device="a \\"b\\""} 1\n' in text
    assert "noc_router_up 1\n" in text and 'noc_backup_failed{device="new"} 1\n' in text


@pytest.mark.parametrize(("argv", "code", "text"), [
    (["status"], 1, "14 of 15"), (["ports"], 0, "ether5"), (["leases", "--missing"], 0, "robot-vacuum"),
    (["leases", "--toml"], 0, "[[device]]"), (["whereis", "tv"], 0, "Gi1/0/6"), (["whereis", "nothing"], 1, "not seen"),
    (["check"], 0, "all 11 checks passed"), (["backup"], 0, "changed"), (["backup", "--max-age", "1"], 1, "never"),
    (["backup", "nope"], 2, "known devices"), (["lights", "status"], 0, "study-1"),
    (["lights", "schedule", "2026-01-15"], 0, "20% red"),
])
def test_cli(house, capsys, argv, code, text):
    assert cli.main(["--demo", *argv]) == code
    out = capsys.readouterr()
    assert text in out.out + out.err


def test_leases_json(house, capsys):
    cli.main(["--demo", "leases", "--json"])
    assert any(r["address"] == "10.20.30.117" for r in json.loads(capsys.readouterr().out))


def test_the_demo_never_broadcasts(house, monkeypatch, capsys):
    def no_sockets(*args, **kwargs):
        raise AssertionError("opened a socket")
    monkeypatch.setattr("socket.socket", no_sockets)
    monkeypatch.setattr("homenoc.demo.install.install", lambda: house)
    assert cli.main(["--demo", "lights", "discover"]) == 0
    out = capsys.readouterr().out
    assert out.count("[[light]]") == len(house[0].lights) and "127.0.0.1" not in out
