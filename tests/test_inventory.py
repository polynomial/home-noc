import tomllib
from pathlib import Path

import pytest

from homenoc.inventory import Host, InventoryError, normalise_mac, parse


def load(text):
    return parse(tomllib.loads(text), Path("inventory.toml"))


@pytest.mark.parametrize("text", ["00-00-5E-00-53-01", "0000.5e00.5301", "0:0:5e:0:53:1", "00005e005301"])
def test_mac_spellings(text):
    assert normalise_mac(text) == "00:00:5e:00:53:01"


@pytest.mark.parametrize("text", ["", "gateway", "00:00:5e:00:53", "00:00:5e:00:53:0g", "deadbeefcafe!"])
def test_not_a_mac(text):
    with pytest.raises(InventoryError):
        normalise_mac(text)


@pytest.mark.parametrize(("text", "message"), [
    ('[router]\nname = "a"', "missing required key 'host'"),
    ('[router]\nname = "a"\nhost = "1"\npassword = "x"', "password_file"),
    ('[router]\nname = "a"\nhost = "1"\n[[device]]\nname = "A"\nhost = "2"', "used by both"),
    ('[[device]]\nname = "a"\nhost = "1"\nmac = "zz"', "not a MAC address"),
])
def test_mistakes_are_explained(text, message):
    with pytest.raises(InventoryError, match=message):
        load(text)


def test_password_file_must_be_private(tmp_path):
    f = tmp_path / "pass"
    f.write_text("hunter2\n")
    f.chmod(0o644)
    host = Host("switch", "10.0.0.1", password_file=str(f))
    with pytest.raises(InventoryError, match="chmod 600"):
        host.password()
    f.chmod(0o600)
    assert host.password() == "hunter2"


def test_bulbs_are_not_monitored_unless_asked():
    inv = load('[[light]]\nname = "a"\nhost = "1"\n[[light]]\nname = "b"\nhost = "2"\nmonitor = true')
    assert [h.monitor for h in inv.lights] == [False, True]
