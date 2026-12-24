"""UPS power logger and its web page.

Most consumer UPSes keep no history, so "did the power blink last night?" has
no answer unless something was watching. This polls upsd (Network UPS Tools)
once a second and:

  * logs every change of power state (on battery, low battery, AVR boost or
    trim, overload, replace battery, lost contact with the UPS) to events.jsonl
    as start/end pairs, plus stretches with no data because the monitor itself
    was down;
  * writes a one-minute summary (input voltage min/avg/max, load, battery) to
    samples/YYYY-MM-DD.jsonl, in UTC;
  * serves a page and a small JSON API.
"""

from __future__ import annotations

import json
import math
import os
import socket
import threading
import time

from homenoc.services import web

UPS = os.environ.get("UPS_NAME", "ups")
UPSD_HOST = os.environ.get("UPSD_HOST", "127.0.0.1")
UPSD_PORT = int(os.environ.get("UPSD_PORT", "3493"))
STATE = os.environ.get("UPS_POWER_DIR", "/var/lib/home-noc/power")
BIND = os.environ.get("UPS_POWER_BIND", "127.0.0.1")
PORT = int(os.environ.get("UPS_POWER_PORT", "8089"))
POLL_S = float(os.environ.get("UPS_POWER_POLL", "1"))
KEEP_DAYS = int(os.environ.get("UPS_POWER_KEEP_DAYS", "400"))
COMM_GRACE_S = 20      # UPS may be silent this long before it counts as "lost contact"
GAP_S = 180            # a hole in the samples longer than this is logged as "no data"
MEM_DAYS = 8           # samples kept in memory for the history API

EVENTS = os.path.join(STATE, "events.jsonl")
SAMPLES = os.path.join(STATE, "samples")

# ups.status flag -> episode kind. An episode starts when the flag appears, ends when it clears.
KINDS = {
    "OB": "battery", "LB": "lowbatt", "BOOST": "boost", "TRIM": "trim", "OVER": "overload",
    "RB": "replace", "FSD": "fsd", "BYPASS": "bypass", "OFF": "off",
}


def num(v, key):
    try:
        return float(v[key])
    except (KeyError, TypeError, ValueError):
        return None


def append_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(obj, separators=(",", ":")) + "\n")


def read_jsonl(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass  # half-written line after a power cut
    except FileNotFoundError:
        pass
    return out


def sample_path(t):
    return os.path.join(SAMPLES, time.strftime("%Y-%m-%d", time.gmtime(t)) + ".jsonl")


def boot_time():
    try:
        with open("/proc/uptime") as f:
            return time.time() - float(f.read().split()[0])
    except OSError:
        return None


class Upsd:
    """Minimal NUT network-protocol client (read-only, no login needed)."""

    def __init__(self):
        self.sock = None
        self.f = None

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = self.f = None

    def fetch(self):
        if self.sock is None:
            self.sock = socket.create_connection((UPSD_HOST, UPSD_PORT), timeout=5)
            self.f = self.sock.makefile("rwb")
        self.f.write(f"LIST VAR {UPS}\n".encode())
        self.f.flush()
        out = {}
        while True:
            raw = self.f.readline()
            if not raw:
                raise ConnectionError("upsd closed the connection")
            line = raw.decode(errors="replace").rstrip("\r\n")
            if line.startswith("ERR"):
                raise RuntimeError(line[4:] or line)
            if line.startswith("BEGIN"):
                continue
            if line.startswith("END"):
                return out
            parts = line.split(" ", 3)  # VAR <ups> <name> "<value>"
            if len(parts) == 4 and parts[0] == "VAR":
                val = parts[3]
                if val.startswith('"') and val.endswith('"'):
                    val = val[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                out[parts[2]] = val


class Logger:
    def __init__(self):
        self.lock = threading.Lock()
        self.vars = {}
        self.flags = set()
        self.last_ok = None
        self.comm_ok = None
        self.comm_err = ""
        self.started = time.time()
        self.first_poll = True
        self.open = {}        # kind -> episode being tracked
        self.recent = []      # in-memory samples, last MEM_DAYS
        self.agg_minute = None
        self.agg = None
        self.last_prune = 0
        self._load()

    # ---- startup ---------------------------------------------------------
    def _load(self):
        for ep in build_episodes(read_jsonl(EVENTS)):
            if ep["end"] is None:
                self.open[ep["kind"]] = {k: v for k, v in ep.items() if k not in ("end", "dur")}
        now = time.time()
        for d in range(MEM_DAYS, -1, -1):
            self.recent.extend(read_jsonl(sample_path(now - d * 86400)))
        self.recent = [s for s in self.recent if s.get("t", 0) >= now - MEM_DAYS * 86400]
        self.recent.sort(key=lambda s: s["t"])
        # A hole since the last sample = the logger (or the whole machine) was not running.
        if self.recent:
            last = self.recent[-1]["t"] + 60
            if now - last > GAP_S:
                bt = boot_time()
                ep = {"kind": "nodata", "start": round(last), "boot": round(bt) if bt else None,
                      "note": "monitor rebooted" if bt and bt > last else "logger restarted"}
                append_json(EVENTS, {"ev": "start", "t": ep["start"], **ep})
                append_json(EVENTS, {"ev": "end", "t": round(now), "kind": "nodata",
                                     "start": ep["start"], "dur": round(now - last)})
        # Comm episodes don't survive a restart: the first poll decides.
        stale_comm = self.open.pop("comm", None)
        if stale_comm:
            append_json(EVENTS, {"ev": "end", "t": round(now), "kind": "comm",
                                 "start": stale_comm["start"],
                                 "dur": round(now - stale_comm["start"]), "approx": True})
        append_json(EVENTS, {"ev": "note", "t": round(now), "kind": "logger",
                             "note": "logger started"})

    # ---- episodes --------------------------------------------------------
    def _start(self, kind, t, extra=None):
        v = self.vars
        ep = {"kind": kind, "start": round(t, 1),
              "vin": num(v, "input.voltage"), "charge": num(v, "battery.charge"),
              "load": num(v, "ups.load"), "watts": num(v, "ups.realpower"),
              "runtime": num(v, "battery.runtime")}
        if extra:
            ep.update(extra)
        self.open[kind] = dict(ep, vin_min=ep["vin"], vin_max=ep["vin"], charge_min=ep["charge"],
                               watts_max=ep["watts"])
        append_json(EVENTS, {"ev": "start", "t": round(t, 1), **ep})

    def _end(self, kind, t, approx=False):
        ep = self.open.pop(kind)
        rec = {"ev": "end", "t": round(t, 1), "kind": kind, "start": ep["start"],
               "dur": round(t - ep["start"], 1),
               "vin_end": num(self.vars, "input.voltage"),
               "charge_end": num(self.vars, "battery.charge"),
               "vin_min": ep.get("vin_min"), "vin_max": ep.get("vin_max"),
               "charge_min": ep.get("charge_min"), "watts_max": ep.get("watts_max")}
        if approx:
            rec["approx"] = True
        append_json(EVENTS, rec)

    def _track(self):
        vin = num(self.vars, "input.voltage")
        ch = num(self.vars, "battery.charge")
        w = num(self.vars, "ups.realpower")
        for ep in self.open.values():
            if vin is not None:
                ep["vin_min"] = vin if ep.get("vin_min") is None else min(ep["vin_min"], vin)
                ep["vin_max"] = vin if ep.get("vin_max") is None else max(ep["vin_max"], vin)
            if ch is not None:
                ep["charge_min"] = ch if ep.get("charge_min") is None else min(ep["charge_min"], ch)
            if w is not None:
                ep["watts_max"] = w if ep.get("watts_max") is None else max(ep["watts_max"], w)

    # ---- polling ---------------------------------------------------------
    def on_vars(self, t, v):
        self.vars = v
        self.last_ok = t
        self.comm_err = ""
        if "comm" in self.open:
            self._end("comm", t)
        self.comm_ok = True
        flags = set(v.get("ups.status", "").split())
        for flag, kind in KINDS.items():
            if flag in flags and kind not in self.open:
                self._start(kind, t)
            elif flag not in flags and kind in self.open:
                # Open since before this logger started: we don't know exactly when it ended.
                self._end(kind, t, approx=self.first_poll)
        self.flags = flags
        self.first_poll = False
        self._track()
        self._add_sample(t, v, flags)

    def on_fail(self, t, err):
        self.comm_err = err
        since = self.last_ok if self.last_ok else self.started
        if self.comm_ok is not False and t - since > COMM_GRACE_S:
            self.comm_ok = False
            if "comm" not in self.open:
                self._start("comm", since, {"error": err})

    def _add_sample(self, t, v, flags):
        a = self.agg
        if a is None:
            a = self.agg = {"n": 0, "vi": [], "ld": [], "w": [], "st": set(),
                            "ch": None, "rt": None}
        a["n"] += 1
        for key, src in (("vi", "input.voltage"), ("ld", "ups.load"), ("w", "ups.realpower")):
            x = num(v, src)
            if x is not None:
                a[key].append(x)
        a["st"] |= flags
        for key, src in (("ch", "battery.charge"), ("rt", "battery.runtime")):
            x = num(v, src)
            if x is not None:
                a[key] = x if a[key] is None else min(a[key], x)
        a["vo"] = num(v, "output.voltage")
        a["bv"] = num(v, "battery.voltage")

    def tick(self, t):
        minute = int(t // 60) * 60
        if self.agg_minute is None:
            self.agg_minute = minute
        if minute != self.agg_minute:
            if self.agg and self.agg["n"]:
                self._write_sample(self.agg_minute, self.agg)
            self.agg = None
            self.agg_minute = minute
        if t - self.last_prune > 86400:
            self.last_prune = t
            self._prune(t)

    def _write_sample(self, m, a):
        def trio(xs):
            return [min(xs), round(sum(xs) / len(xs), 1), max(xs)] if xs else None

        s = {"t": m, "vi": trio(a["vi"]), "ld": trio(a["ld"]), "w": trio(a["w"]),
             "vo": a.get("vo"), "ch": a["ch"], "rt": a["rt"], "bv": a.get("bv"),
             "st": " ".join(sorted(a["st"])), "n": a["n"]}
        append_json(sample_path(m), s)
        self.recent.append(s)
        cut = m - MEM_DAYS * 86400
        if self.recent and self.recent[0]["t"] < cut:
            self.recent = [x for x in self.recent if x["t"] >= cut]

    def _prune(self, t):
        cut = time.strftime("%Y-%m-%d", time.gmtime(t - KEEP_DAYS * 86400))
        try:
            for name in os.listdir(SAMPLES):
                if name.endswith(".jsonl") and name[:10] < cut:
                    os.remove(os.path.join(SAMPLES, name))
        except FileNotFoundError:
            pass

    def run(self):
        client = Upsd()
        while True:
            t = time.time()
            try:
                v = client.fetch()
                ok, err = True, ""
            except Exception as e:  # any failure means no data this round
                client.close()
                ok, err, v = False, str(e) or type(e).__name__, None
            with self.lock:
                try:
                    if ok:
                        self.on_vars(t, v)
                    else:
                        self.on_fail(t, err)
                    self.tick(t)
                except Exception as e:  # never let the poller die
                    print(f"ups-power: poll handling failed: {e!r}", flush=True)
            time.sleep(max(0.05, POLL_S - (time.time() - t)))

    # ---- API views -------------------------------------------------------
    def status(self):
        with self.lock:
            now = time.time()
            last_batt = None
            for ep in build_episodes(read_jsonl(EVENTS)):
                if ep["kind"] == "battery" and ep["end"]:
                    last_batt = ep
            return {
                "now": now, "ups": UPS, "vars": self.vars, "flags": sorted(self.flags),
                "comm_ok": self.comm_ok, "comm_err": self.comm_err, "last_ok": self.last_ok,
                "open": {k: v["start"] for k, v in self.open.items()},
                "last_battery": last_batt, "logger_started": self.started,
                "monitor_boot": boot_time(), "first_sample": self.recent[0]["t"] if self.recent else None,
            }

    def history(self, hours):
        now = time.time()
        frm = now - hours * 3600
        if hours <= MEM_DAYS * 24:
            with self.lock:
                rows = [s for s in self.recent if s["t"] >= frm]
        else:
            rows = []
            d = math.ceil(hours / 24) + 1
            for i in range(d, -1, -1):
                rows.extend(s for s in read_jsonl(sample_path(now - i * 86400)) if s.get("t", 0) >= frm)
            rows.sort(key=lambda s: s["t"])
        step = max(60, math.ceil(hours * 60 / 720) * 60)
        buckets = {}
        for s in rows:
            k = int(s["t"] // step * step)
            b = buckets.get(k)
            if b is None:
                b = buckets[k] = {"vi": [], "ld": [], "w": [], "ch": [], "rt": [], "st": set(), "n": 0}
            b["n"] += 1
            for key in ("vi", "ld", "w"):
                if s.get(key):
                    b[key].append(s[key])
            for key in ("ch", "rt"):
                if s.get(key) is not None:
                    b[key].append(s[key])
            b["st"].update((s.get("st") or "").split())

        def agg(tr):
            if not tr:
                return None, None, None
            return (min(x[0] for x in tr), round(sum(x[1] for x in tr) / len(tr), 1),
                    max(x[2] for x in tr))

        out = []
        for k in sorted(buckets):
            b = buckets[k]
            vi, ld, w = agg(b["vi"]), agg(b["ld"]), agg(b["w"])
            out.append([k, vi[0], vi[1], vi[2], ld[1], ld[2], w[1], w[2],
                        min(b["ch"]) if b["ch"] else None, min(b["rt"]) if b["rt"] else None,
                        " ".join(sorted(b["st"]))])
        return {"now": now, "from": frm, "step": step,
                "cols": ["t", "vin_min", "vin_avg", "vin_max", "load_avg", "load_max",
                         "watts_avg", "watts_max", "charge_min", "runtime_min", "status"],
                "rows": out}

    def events(self, days):
        now = time.time()
        cut = now - days * 86400
        eps = [e for e in build_episodes(read_jsonl(EVENTS))
               if e["end"] is None or e["start"] >= cut or (e["end"] or 0) >= cut]
        eps.sort(key=lambda e: e["start"], reverse=True)
        return {"now": now, "days": days, "episodes": eps}


def build_episodes(lines):
    """Pair start/end lines into episodes; unmatched starts are ongoing (end None)."""
    open_, done = {}, []
    for ln in lines:
        ev, kind = ln.get("ev"), ln.get("kind")
        if ev == "start":
            if kind in open_:  # restarted while open and the flag is still set: keep the first
                continue
            open_[kind] = {k: v for k, v in ln.items() if k not in ("ev", "t")}
        elif ev == "end":
            ep = open_.pop(kind, None) or {"kind": kind, "start": ln.get("start")}
            ep.update({k: v for k, v in ln.items() if k not in ("ev", "t", "start")})
            ep["end"] = ln["t"]
            ep["dur"] = ln.get("dur", round(ln["t"] - (ep.get("start") or ln["t"]), 1))
            done.append(ep)
        elif ev == "note":
            done.append({"kind": kind, "start": ln["t"], "end": ln["t"], "dur": 0,
                         "note": ln.get("note")})
    for ep in open_.values():
        ep["end"] = None
        ep["dur"] = None
        done.append(ep)
    return done


def routes(logger: Logger) -> web.Routes:
    return {
        "/": web.page("ups_power.html"),
        "/api/status": lambda q: logger.status(),
        "/api/history": lambda q: logger.history(web.number(q, "hours", 24, 1, KEEP_DAYS * 24)),
        "/api/events": lambda q: logger.events(web.number(q, "days", 30, 1, KEEP_DAYS)),
    }


def start() -> Logger:
    os.makedirs(SAMPLES, exist_ok=True)
    logger = Logger()
    threading.Thread(target=logger.run, name="poller", daemon=True).start()
    return logger


def main() -> None:
    logger = start()
    print(f"ups-power: polling {UPS}@{UPSD_HOST}:{UPSD_PORT}, serving http://{BIND}:{PORT}/", flush=True)
    web.serve(BIND, PORT, routes(logger)).serve_forever()


if __name__ == "__main__":
    main()
