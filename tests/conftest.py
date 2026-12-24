import pytest

from homenoc import checks, ssh
from homenoc.demo.install import install
from homenoc.devices import tplink
from homenoc.lights import lan


@pytest.fixture
def house(tmp_path, monkeypatch):
    """(inventory, world): the demo house, with everything it replaces put back afterwards."""
    monkeypatch.setenv("NOC_DEMO_BACKUPS", str(tmp_path / "backups"))
    monkeypatch.setenv("NOC_SWITCH_PASSWORD", "")
    for module, name in ((ssh, "run"), (tplink, "connect"), (checks, "ping"), (checks, "dns_query"), (checks, "http_ok"),
                         (lan, "discover")):
        monkeypatch.setattr(module, name, getattr(module, name))
    inv, world = install()
    world.down.clear()
    return inv, world
