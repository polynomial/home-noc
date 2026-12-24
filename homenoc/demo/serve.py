"""`noc demo`: every web page, on this computer, with an invented house behind it."""

from __future__ import annotations

import datetime as dt
import tempfile
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from homenoc.backup import Backup
from homenoc.demo import history
from homenoc.demo.install import install
from homenoc.demo.upsd import FakeUpsd
from homenoc.lights.controller import Controller
from homenoc.lights.service import endpoints
from homenoc.services import dashboard, ups_power, web


def build(root: Path) -> tuple[web.Routes, web.Actions]:
    now = time.time()
    inv, _ = install()
    inv.backup["dir"] = str(root / "backups")
    ups_power.STATE, ups_power.EVENTS, ups_power.SAMPLES = (
        str(root / "power"), str(root / "power" / "events.jsonl"), str(root / "power" / "samples"))
    ups_power.UPSD_HOST, ups_power.UPSD_PORT = "127.0.0.1", FakeUpsd(jitter=True).port
    history.power(ups_power, now)
    history.wifi(root / "wifi", now)
    Backup(inv).run()
    pinger = dashboard.Pinger(inv, {"Power": "power/", "Lights": "lights/", "Wi-Fi survey": "wifi/"})
    history.pings(pinger, now)
    threading.Thread(target=pinger.run, daemon=True).start()
    # The lights' clock starts at 10:00 whatever the time is, so that there is something to see.
    zone = ZoneInfo(inv.site["timezone"])
    offset = dt.datetime.now(zone).replace(hour=10, minute=0, second=0) - dt.datetime.now(zone)
    lights = Controller(inv, root / "lights.json", clock=lambda: dt.datetime.now(zone) + offset)
    lights.tick(0)
    threading.Thread(target=lights.run, daemon=True).start()
    pages, actions = endpoints(lights)
    return {**dashboard.routes(pinger, root / "wifi"), **web.mount("/power", ups_power.routes(ups_power.start())),
            **web.mount("/lights", pages)}, web.mount("/lights", actions)


def serve(port: int) -> int:
    with tempfile.TemporaryDirectory(prefix="home-noc-demo-") as tmp:
        server = web.serve("127.0.0.1", port, *build(Path(tmp)))
        print(f"Demo with made-up data: http://127.0.0.1:{port}/  (Ctrl-C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print()
    return 0
