# Boots a monitor with everything enabled and checks that each part answers, that a power cut is
# logged, and that a low battery shuts the machine down.
self: { lib, pkgs, ... }:
{
  name = "home-noc";

  nodes.monitor = { config, ... }: {
    imports = [ self.nixosModules.default ];
    virtualisation.memorySize = 2048;
    boot.kernelModules = [ "mac80211_hwsim" ];      # a pretend Wi-Fi card
    environment.etc."home-noc.env".text = "NOC_SWITCH_PASSWORD=unused\n";
    services.home-noc = {
      enable = true;
      inventory = ../examples/inventory.toml;
      environmentFile = "/etc/home-noc.env";
      openFirewall = true;
      backup.enable = true;
      latency.enable = true;
      metrics.enable = true;
      lights.enable = true;
      wifiSurvey.enable = true;
      ups = {
        enable = true;
        driver = "dummy-ups";
        port = "/run/ups.dev";
      };
    };
    systemd.tmpfiles.rules = [ "C /run/ups.dev 0644 root root - ${pkgs.writeText "ups.dev" ''
      ups.status: OL
      battery.charge: 100
      battery.runtime: 1800
      input.voltage: 230
      ups.load: 20
    ''}" ];
    systemd.services.upsdrv.after = [ "systemd-tmpfiles-setup.service" ];
    environment.systemPackages = [ pkgs.jq ];
  };

  testScript = ''
    import json

    def get(path, port=80):
        return monitor.succeed(f"curl -fsS http://localhost:{port}{path}")

    def ups(status, charge):
        monitor.succeed(f"sed -i 's/^ups.status:.*/ups.status: {status}/; s/^battery.charge:.*/battery.charge: {charge}/' /run/ups.dev")

    monitor.wait_for_unit("multi-user.target")

    with subtest("pages"):
        for unit, port in [("noc-dashboard", 8088), ("noc-power", 8089), ("noc-lights", 8090), ("noc-exporter", 9117)]:
            monitor.wait_for_unit(unit)
            monitor.wait_for_open_port(port)
        for page, text in [("/", "home-noc"), ("/power/", "Power"), ("/lights/", "Lights"), ("/wifi/", "Wi-Fi")]:
            assert text in get(page), page
        monitor.succeed("curl -fsS -o /dev/null -w '%{redirect_url}' http://localhost/power | grep -q /power/")

    with subtest("dashboard pings without privileges"):
        monitor.succeed("ip addr add 10.20.0.1/32 dev lo")
        monitor.wait_until_succeeds("curl -fsS localhost/api/overview | jq -e '.groups.Network[] | select(.name == \"gateway\") | .state == \"up\"'", timeout=120)
        monitor.wait_until_succeeds("curl -fsS localhost/api/overview | jq -e '.groups.Servers[0].state == \"down\"'", timeout=120)

    with subtest("lights: other sites cannot press the buttons"):
        monitor.fail("curl -fsS -X POST localhost/lights/api/resume")
        monitor.succeed("curl -fsS -X POST -H 'X-Home-Noc: 1' localhost/lights/api/presence -d '{\"here\":true}'")

    with subtest("a site that points its own name here is refused"):
        for path in ["/", "/lights/", "/power/", "/wifi/"]:
            monitor.succeed(f"curl -fsS -o /dev/null -H 'Host: mon.local' localhost{path}")
            monitor.fail(f"curl -fsS -o /dev/null -H 'Host: evil.example' localhost{path}")
        monitor.fail("curl -fsS -X POST -H 'Host: evil.example' -H 'X-Home-Noc: 1' localhost/lights/api/resume")

    with subtest("Wi-Fi survey"):
        monitor.succeed("systemctl start noc-wifi-survey")
        assert len(json.loads(get("/wifi/api/history?days=1"))["scans"]) == 1

    with subtest("backup: one dead device does not stop the others, but the run fails"):
        monitor.succeed("mkdir -p /etc/nixos && echo '{ }' > /etc/nixos/configuration.nix")
        monitor.fail("systemctl start noc-backup")
        monitor.succeed("runuser -u home-noc -- git -C /var/lib/home-noc/home-noc-backups show HEAD:mon/etc/nixos/configuration.nix")
        assert "noc_backup_last_success_timestamp_seconds{device=\"mon\"}" in get("/metrics", 9117)

    with subtest("latency"):
        monitor.wait_for_unit("smokeping")
        monitor.wait_for_open_port(8081)
        assert "gateway" in get("/smokeping.fcgi?target=g1", 8081)

    with subtest("metrics"):
        monitor.wait_for_unit("prometheus")
        monitor.wait_for_open_port(3000, timeout=300)
        monitor.wait_until_succeeds("curl -fsS 'localhost:9090/api/v1/query?query=noc_router_up' | jq -e '.data.result | length == 1'", timeout=120)
        monitor.wait_until_succeeds("curl -fsS localhost:3000/api/dashboards/uid/home-noc | jq -e '.dashboard.panels | length == 6'", timeout=60)
        monitor.succeed("curl -fsS 'localhost:9116/metrics' >/dev/null")
        as_admin = "curl -fsS --user \"admin\":{} localhost:3000/api/org/users"
        monitor.succeed(as_admin.format("$(cat /var/lib/grafana/admin_password)"))
        monitor.fail(as_admin.format("admin"))

    with subtest("a power cut is logged"):
        monitor.wait_until_succeeds("curl -fsS localhost/power/api/status | jq -e '.comm_ok and (.flags == [\"OL\"])'", timeout=60)
        ups("OB DISCHRG", 80)
        monitor.wait_until_succeeds("curl -fsS localhost/power/api/status | jq -e '.open.battery'", timeout=60)
        ups("OL CHRG", 81)
        monitor.wait_until_succeeds("curl -fsS localhost/power/api/events | jq -e '.episodes[] | select(.kind == \"battery\" and .dur > 0)'", timeout=60)

    with subtest("nothing failed that should not have"):
        failed = monitor.succeed("systemctl --failed --plain --no-legend | awk '{print $1}'").split()
        assert failed == ["noc-backup.service"], failed

    with subtest("a low battery shuts the machine down, without cutting the outlets"):
        monitor.fail("grep -q POWERDOWNFLAG /etc/nut/upsmon.conf")
        ups("OB LB", 5)
        monitor.wait_for_shutdown()
  '';
}
