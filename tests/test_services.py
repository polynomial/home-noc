import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from homenoc.demo.upsd import ON_LINE, FakeUpsd
from homenoc.services import dashboard, ups_power, web, wifi_survey


@pytest.fixture
def ups(tmp_path, monkeypatch):
    monkeypatch.setattr(ups_power, "EVENTS", str(tmp_path / "events.jsonl"))
    monkeypatch.setattr(ups_power, "SAMPLES", str(tmp_path / "samples"))
    return ups_power


def episodes(ups):
    return [e for e in ups.build_episodes(ups.read_jsonl(ups.EVENTS)) if e["kind"] != "logger"]


def test_power_cut_is_logged_with_its_worst_values(ups):
    log, t = ups.Logger(), time.time()
    log.on_vars(t, ON_LINE)
    log.on_vars(t + 1, {**ON_LINE, "ups.status": "OB DISCHRG", "input.voltage": "0", "battery.charge": "98"})
    log.on_vars(t + 60, {**ON_LINE, "ups.status": "OB DISCHRG", "input.voltage": "0", "battery.charge": "71"})
    log.on_vars(t + 90, ON_LINE)
    (cut,) = episodes(ups)
    assert (cut["kind"], cut["dur"], cut["vin_min"], cut["charge_min"]) == ("battery", 89, 0, 71)


def test_power_cut_that_outlasts_the_logger(ups):
    t = time.time()
    ups.Logger().on_vars(t, {**ON_LINE, "ups.status": "OB"})
    assert episodes(ups)[0]["end"] is None
    ups.Logger().on_vars(t + 50, ON_LINE)
    assert episodes(ups)[0]["approx"] is True


def test_silence_is_logged_once(ups):
    log, t = ups.Logger(), time.time()
    log.on_vars(t, ON_LINE)
    for s in range(1, 60):
        log.on_fail(t + s, "refused")
    log.on_vars(t + 60, ON_LINE)
    assert [(e["kind"], e["dur"]) for e in episodes(ups)] == [("comm", 60)]


def test_hole_in_the_samples_and_half_written_line(ups):
    ups.append_json(ups.sample_path(time.time() - 3600), {"t": int(time.time() - 3600), "vi": [230, 230, 230]})
    with open(ups.sample_path(time.time()), "a") as f:
        f.write('{"t": 17')
    ups.Logger()
    assert [e["kind"] for e in episodes(ups)] == ["nodata"]


def test_reads_a_real_socket(ups, monkeypatch):
    monkeypatch.setattr(ups, "UPSD_HOST", "127.0.0.1")
    monkeypatch.setattr(ups, "UPSD_PORT", FakeUpsd().port)
    assert ups.Upsd().fetch()["ups.status"] == "OL"


SCAN = """BSS 00:00:5e:00:53:60(on wlan0)
\tfreq: 5220.0
\tcapability: ESS Privacy (0x0011)
\tsignal: -43.00 dBm
\tSSID: Example House
\tRSN:\t * Version: 1
\t\t * Authentication suites: PSK SAE
BSS 00:00:5e:00:53:b6(on wlan0)
\tfreq: 2437
\tsignal: -82.00 dBm
\tSSID: \\x00\\x00
\tcapability: ESS (0x0001)
"""


def test_wifi_scan(tmp_path):
    nets = wifi_survey.parse_scan(SCAN)
    assert [(n["ssid"], n["band"], n["ch"], n["dbm"], n["sec"]) for n in nets] == [
        ("Example House", "5", 44, -43, "WPA2/3"), ("", "2.4", 6, -82, "open")]
    wifi_survey.save(nets, time.time() - 10 * 86400, tmp_path)
    wifi_survey.save(nets, root=tmp_path)
    assert len(wifi_survey.history(7, tmp_path)["scans"]) == 1
    assert len(wifi_survey.history(30, tmp_path)["scans"]) == 2


def test_dashboard_needs_two_misses(house):
    inv, world = house
    p = dashboard.Pinger(inv)
    p.poll(1000)
    world.down.add("nas")
    p.poll(1030)
    assert "nas" not in p.down_since
    p.poll(1060)
    assert p.down_since == {"nas": 1030}
    nas = p.overview()["groups"]["Servers"][0]
    assert nas["state"] == "down" and nas["ms"] is None
    world.down.clear()
    p.poll(1090)
    assert not p.down_since


def test_web(monkeypatch):
    def boom(q):
        raise RuntimeError("secret detail")

    server = web.serve("127.0.0.1", 0, {"/": lambda q: {"n": web.number(q, "n", 5, 1, 10)}, "/boom": boom, "/dir/": lambda q: 1},
                       {"/do": lambda body: body})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, data=None, **headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data, headers)) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    for query, n in (("", 5), ("?n=7", 7), ("?n=99", 10), ("?n=nan", 5), ("?n=x", 5)):
        assert json.loads(call("/" + query)[1]) == {"n": n}
    assert call("/nope")[0] == 404
    assert call("/dir")[0] == 200
    code, body = call("/boom")
    assert code == 500 and b"secret" not in body
    ok = {"X-Home-Noc": "1"}
    monkeypatch.setenv("NOC_HOSTS", "mon.local")
    for name, code in (("mon.local", 200), ("MON.local:80", 200), ("mon", 200), ("10.20.0.10", 200), ("[::1]:80", 200),
                       ("evil.example", 403), ("mon.local.evil.example", 403), ("[bad", 403), ("", 403)):
        assert call("/", Host=name)[0] == code, name
        assert call("/do", b"{}", Host=name, **ok)[0] == code, name
    assert call("/do", b'{"a": 1}')[0] == 403
    assert call("/do", b'{"a": 1}', **ok) == (200, b'{"a":1}')
    assert call("/do", b"[]", **ok)[0] == 400
    assert call("/do", b"{" * 5000, **ok)[0] == 400
