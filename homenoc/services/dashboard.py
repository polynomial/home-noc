"""The landing page: is everything up, how fast does it answer, and are the backups fresh?

Pings every monitored host in the inventory and keeps the last few hours in
memory. Long-term latency history is SmokePing's job; this page answers "what
is wrong right now" without waiting for a graph to load.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from pathlib import Path

from homenoc import backup, checks, inventory
from homenoc.inventory import Host, Inventory
from homenoc.services import web, wifi_survey

BIND = os.environ.get("NOC_DASHBOARD_BIND", "127.0.0.1")
PORT = int(os.environ.get("NOC_DASHBOARD_PORT", "8088"))
EVERY_S = 30
KEEP = 240              # two hours of samples
DOWN_AFTER = 2          # consecutive misses; one lost ping on Wi-Fi is not an outage


class Pinger:
    def __init__(self, inv: Inventory, links: dict[str, str] | None = None):
        self.inv, self.links = inv, links or {}
        self.hosts = [Host(t.get("name", t["host"]), t["host"], group="Internet") for t in inv.internet if "host" in t]
        self.hosts += [h for h in inv.all_hosts() if h.monitor]
        self.samples: dict[str, deque] = {h.name: deque(maxlen=KEEP) for h in self.hosts}
        self.down_since: dict[str, float] = {}
        self.updated: float | None = None

    def poll(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        for name, ms in checks.ping_all(self.hosts, 1).items():
            row = self.samples[name]
            row.append(ms)
            if ms is not None:
                self.down_since.pop(name, None)
            elif len(row) >= DOWN_AFTER and all(v is None for v in list(row)[-DOWN_AFTER:]):
                self.down_since.setdefault(name, now - (DOWN_AFTER - 1) * EVERY_S)
        self.updated = now

    def run(self) -> None:
        while True:
            started = time.time()
            try:
                self.poll()
            except Exception as e:      # keep polling whatever happens
                print(f"dashboard: poll failed: {e!r}", flush=True)
            time.sleep(max(1, EVERY_S - (time.time() - started)))

    def backups(self) -> list[dict]:
        path = Path(self.inv.backup.get("dir", "~/home-noc-backups")).expanduser() / backup.STATUS
        try:
            status = json.loads(path.read_text())
        except (OSError, ValueError):
            return []
        return [{"name": n, "last": s.get("last_success"), "error": s.get("error")} for n, s in status.items()]

    def overview(self) -> dict:
        groups: dict[str, list] = {}
        for h in self.hosts:
            row = list(self.samples[h.name])
            alive = any(v is not None for v in row[-DOWN_AFTER:])
            groups.setdefault(h.group, []).append({
                "name": h.name, "host": h.host, "ms": row[-1] if row else None,
                "state": "down" if h.name in self.down_since else "up" if alive else "wait",
                "down_since": self.down_since.get(h.name),
                "loss": round(100 * sum(v is None for v in row) / len(row), 1) if row else None,
                "history": row[-60:]})
        return {"now": time.time(), "updated": self.updated, "every": EVERY_S, "site": self.inv.site.get("name", "Home"),
                "groups": groups, "backups": self.backups(), "links": self.links}


def routes(pinger: Pinger, wifi_dir: Path = wifi_survey.DIR) -> web.Routes:
    return {
        "/": web.page("dashboard.html"),
        "/api/overview": lambda q: pinger.overview(),
        "/wifi/": web.page("wifi_survey.html"),
        "/wifi/api/history": lambda q: wifi_survey.history(web.number(q, "days", 7, 0.1, 400), wifi_dir),
    }


def main() -> None:
    pinger = Pinger(inventory.load(), json.loads(os.environ.get("NOC_DASHBOARD_LINKS", "{}")))
    threading.Thread(target=pinger.run, daemon=True).start()
    print(f"dashboard: watching {len(pinger.hosts)} hosts, serving http://{BIND}:{PORT}/", flush=True)
    web.serve(BIND, PORT, routes(pinger)).serve_forever()


if __name__ == "__main__":
    main()
