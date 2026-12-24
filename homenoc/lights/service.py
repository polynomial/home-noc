"""The lights daemon: the control loop, a page and a small HTTP API."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from homenoc import inventory
from homenoc.lights.controller import Controller
from homenoc.services import web

BIND = os.environ.get("NOC_LIGHTS_BIND", "127.0.0.1")
PORT = int(os.environ.get("NOC_LIGHTS_PORT", "8090"))
STATE = Path(os.environ.get("NOC_LIGHTS_STATE", "/var/lib/home-noc/lights/state.json"))


def endpoints(c: Controller) -> tuple[web.Routes, web.Actions]:
    page = (Path(__file__).with_name("lights.html")).read_bytes()
    return ({"/": lambda q: ("text/html; charset=utf-8", page), "/api/state": lambda q: c.overview()},
            {"/api/set": c.set, "/api/resume": lambda b: c.resume(), "/api/sunrise": lambda b: c.start_sunrise(),
             "/api/presence": lambda b: c.seen(b.get("here") is True)})


def main() -> None:
    controller = Controller(inventory.load(), STATE)
    threading.Thread(target=controller.run, daemon=True).start()
    print(f"lights: {len(controller.bulbs)} bulbs, serving http://{BIND}:{PORT}/", flush=True)
    web.serve(BIND, PORT, *endpoints(controller)).serve_forever()


if __name__ == "__main__":
    main()
