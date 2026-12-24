self:
{ config, lib, pkgs, ... }:

let
  cfg = config.services.home-noc;
  inherit (lib) mkEnableOption mkIf mkMerge mkOption types;

  inv = builtins.fromTOML (builtins.readFile cfg.inventory);
  stateDir = "/var/lib/home-noc";
  one = key: lib.optional (inv ? ${key}) inv.${key};
  infrastructure = map (h: { group = "Network"; } // h) (one "router" ++ (inv.switch or [ ]) ++ one "unifi" ++ one "monitor");
  devices = map (h: { group = "Devices"; } // h) (inv.device or [ ]);
  monitored = lib.filter (h: h.monitor or true) (infrastructure ++ devices);

  service = description: extra: lib.recursiveUpdate {
    inherit description;
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    path = [ pkgs.openssh pkgs.git pkgs.iputils pkgs.iproute2 pkgs.iw ];
    environment = {
      NOC_INVENTORY = "${cfg.inventory}";
      NOC_ON_MONITOR = "1";
      NOC_HOSTS = cfg.hostName;
      HOME = stateDir;
      PYTHONUNBUFFERED = "1";
    };
    serviceConfig = {
      User = "home-noc";
      Group = "home-noc";
      StateDirectory = "home-noc";
      StateDirectoryMode = "0750";
      EnvironmentFile = lib.optional (cfg.environmentFile != null) cfg.environmentFile;
      Restart = "always";
      RestartSec = 5;
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectControlGroups = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      SystemCallArchitectures = "native";
    };
  } extra;
  oneshot = description: extra: lib.recursiveUpdate (service description {
    wantedBy = lib.mkForce [ ];
    serviceConfig = { Type = "oneshot"; Restart = "no"; };
  }) extra;
  run = module: "${cfg.package}/bin/noc-service ${module}";

  proxy = port: {
    proxyPass = "http://127.0.0.1:${toString port}/";
    recommendedProxySettings = true;        # passes on the Host header, which the services check
    extraConfig = ''
      gzip on;
      gzip_types application/json;
    '';
  };

  # SmokePing sections are named by position; the label people see is the menu entry.
  smokeping =
    let
      groups = lib.unique (map (h: h.group) monitored);
      entry = i: h: ''
        ++ t${toString i}
        menu = ${h.name}
        title = ${h.name} (${h.host})
        host = ${h.host}
      '';
      group = i: g: ''
        + g${toString i}
        menu = ${g}
        title = ${g}

        ${lib.concatStrings (lib.imap1 entry (lib.filter (h: h.group == g) monitored))}
      '';
      internet = lib.filter (t: t ? host) (inv.internet or [ ]);
    in
    ''
      probe = FPing
      menu = Top
      title = ${inv.site.name or "Home"}: latency
      remark = Round-trip time and packet loss to everything in the inventory.

    '' + lib.optionalString (internet != [ ]) ''
      + internet
      menu = Internet
      title = Internet

      ${lib.concatStrings (lib.imap1 (i: t: entry i ({ name = t.host; } // t)) internet)}
    '' + lib.concatStrings (lib.imap1 group groups);
in
{
  options.services.home-noc = {
    enable = mkEnableOption "the home-noc services on this machine";

    inventory = mkOption {
      type = types.path;
      example = lib.literalExpression "./inventory.toml";
      description = "The inventory file. It is copied to the world-readable Nix store; it must hold no secrets.";
    };

    package = mkOption {
      type = types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalMD "this flake's package";
      description = "The home-noc package.";
    };

    hostName = mkOption {
      type = types.str;
      default = "mon.local";
      description = "Name the web pages are served under. Add it to your router's DNS. Apart from this one, only the machine's address and names without a dot are answered.";
    };

    environmentFile = mkOption {
      type = types.nullOr types.str;
      default = null;
      example = "/etc/home-noc.env";
      description = "File with secrets the inventory refers to by `password_env`, such as `NOC_SWITCH_PASSWORD=...`.";
    };

    openFirewall = mkOption {
      type = types.bool;
      default = false;
      description = "Open the web ports (80, and those of SmokePing and Grafana if enabled). There is no login on the pages.";
    };

    dashboard.enable = mkOption {
      type = types.bool;
      default = true;
      description = "The landing page: what is up, what is down, how old the backups are.";
    };

    backup = {
      enable = mkEnableOption "scheduled configuration backups";
      schedule = mkOption {
        type = types.str;
        default = "daily";
        description = "When to run, as a systemd calendar expression.";
      };
    };

    latency = {
      enable = mkEnableOption "SmokePing for every monitored host in the inventory";
      port = mkOption {
        type = types.port;
        default = 8081;
        description = "Port SmokePing's pages are served on.";
      };
    };

    metrics = {
      enable = mkEnableOption "Prometheus and Grafana, with SNMP port counters and per-device traffic";
      port = mkOption {
        type = types.port;
        default = 3000;
        description = "Port Grafana is served on.";
      };
      snmpCommunity = mkOption {
        type = types.str;
        default = "public";
        description = ''
          SNMP v2c community of the router and switches. SNMP v2c is plaintext and this value ends up in the
          Nix store, so treat it as a name and not a password: make it read-only on the devices.
        '';
      };
      retention = mkOption {
        type = types.str;
        default = "30d";
        description = "How long Prometheus keeps samples.";
      };
    };

    ups = {
      enable = mkEnableOption "UPS power logging, and a clean shutdown when the battery runs low";
      driver = mkOption {
        type = types.str;
        default = "usbhid-ups";
        description = "Network UPS Tools driver; see https://networkupstools.org/stable-hcl.html.";
      };
      port = mkOption {
        type = types.str;
        default = "auto";
        description = "Port for the driver. `auto` finds a USB UPS.";
      };
      directives = mkOption {
        type = types.listOf types.str;
        default = [ ];
        example = [ "vendorid = 051d" ];
        description = "Extra lines for this UPS in ups.conf.";
      };
      killPower = mkOption {
        type = types.bool;
        default = false;
        description = ''
          After shutting this machine down on a low battery, tell the UPS to switch its outlets off until mains
          returns. This is what makes the machine boot again by itself, but it also cuts power to
          **everything else** plugged into the battery outlets.
        '';
      };
    };

    wifiSurvey = {
      enable = mkEnableOption "an hourly survey of the Wi-Fi networks in range";
      interface = mkOption {
        type = types.str;
        default = "";
        example = "wlan0";
        description = "Wi-Fi interface to scan with. Empty means the first one.";
      };
    };

    lights.enable = mkEnableOption "the schedule for the LIFX bulbs in the inventory";
  };

  config = mkIf cfg.enable (mkMerge [
    {
      assertions = [
        {
          assertion = !cfg.lights.enable || (inv ? lights && inv ? light);
          message = "services.home-noc.lights needs a [lights] section and [[light]] entries in the inventory";
        }
        {
          assertion = !cfg.metrics.enable || inv ? router || inv ? switch;
          message = "services.home-noc.metrics needs a [router] or a [[switch]] in the inventory";
        }
      ];
      users.users.home-noc = { isSystemUser = true; group = "home-noc"; home = stateDir; };
      users.groups.home-noc = { };
      environment.systemPackages = [ cfg.package pkgs.git ];       # git: to look through the backups
      environment.variables.NOC_INVENTORY = "${cfg.inventory}";
      services.nginx = {
        enable = true;
        virtualHosts.${cfg.hostName}.default = true;
      };
      networking.firewall.allowedTCPPorts = mkIf cfg.openFirewall
        ([ 80 ] ++ lib.optional cfg.latency.enable cfg.latency.port ++ lib.optional cfg.metrics.enable cfg.metrics.port);
    }

    (mkIf cfg.dashboard.enable {
      systemd.services.noc-dashboard = service "home-noc dashboard" {
        environment.NOC_DASHBOARD_LINKS = builtins.toJSON (
          lib.optionalAttrs cfg.ups.enable { Power = "power/"; }
          // lib.optionalAttrs cfg.lights.enable { Lights = "lights/"; }
          // lib.optionalAttrs cfg.wifiSurvey.enable { "Wi-Fi survey" = "wifi/"; }
          // lib.optionalAttrs cfg.latency.enable { Latency = "http://${cfg.hostName}:${toString cfg.latency.port}/"; }
          // lib.optionalAttrs cfg.metrics.enable { Traffic = "http://${cfg.hostName}:${toString cfg.metrics.port}/d/home-noc"; });
        serviceConfig.ExecStart = run "dashboard";
      };
      services.nginx.virtualHosts.${cfg.hostName}.locations."/" = proxy 8088;
    })

    (mkIf cfg.backup.enable {
      systemd.services.noc-backup = oneshot "Back up device configurations" {
        after = [ "network-online.target" ];
        wants = [ "network-online.target" ];
        serviceConfig.ExecStart = "${cfg.package}/bin/noc backup";
      };
      systemd.timers.noc-backup = {
        wantedBy = [ "timers.target" ];
        timerConfig = { OnCalendar = cfg.backup.schedule; Persistent = true; RandomizedDelaySec = "10min"; };
      };
    })

    (mkIf cfg.latency.enable {
      services.smokeping = {
        enable = true;
        hostName = cfg.hostName;
        host = cfg.hostName;
        cgiUrl = "http://${cfg.hostName}:${toString cfg.latency.port}/smokeping.fcgi";
        owner = "home-noc";
        targetConfig = smokeping;
      };
      services.nginx.virtualHosts.smokeping.listen = [
        { addr = "0.0.0.0"; port = cfg.latency.port; }
      ];
    })

    (mkIf cfg.ups.enable {
      power.ups = {
        enable = true;
        mode = "standalone";
        upsd.listen = [ { address = "127.0.0.1"; } ];
        ups.ups = { inherit (cfg.ups) driver port directives; description = "home-noc"; };
        # upsd only listens on this machine, so the password protects nothing; upsmon insists on having one.
        users.upsmon = {
          passwordFile = "${pkgs.writeText "upsmon-password" "localhost-only"}";
          upsmon = "primary";
        };
        upsmon.monitor.ups = { system = "ups@localhost"; user = "upsmon"; type = "primary"; };
        upsmon.settings.POWERDOWNFLAG = mkIf (!cfg.ups.killPower) null;
      };
      systemd.services.noc-power = service "UPS power log" {
        after = [ "upsd.service" "upsdrv.service" ];
        environment = { UPS_NAME = "ups"; UPS_POWER_DIR = "${stateDir}/power"; };
        serviceConfig.ExecStart = run "ups_power";
      };
      services.nginx.virtualHosts.${cfg.hostName}.locations = {
        "= /power".return = "301 /power/";
        "/power/" = proxy 8089;
      };
    })

    (mkIf cfg.wifiSurvey.enable {
      systemd.services.noc-wifi-survey = oneshot "Record the Wi-Fi networks in range" {
        environment = { WIFI_SURVEY_DIR = "${stateDir}/wifi"; WIFI_SURVEY_INTERFACE = cfg.wifiSurvey.interface; };
        serviceConfig = {
          ExecStart = run "wifi_survey";
          AmbientCapabilities = [ "CAP_NET_ADMIN" ];
          CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
        };
      };
      systemd.timers.noc-wifi-survey = {
        wantedBy = [ "timers.target" ];
        timerConfig = { OnCalendar = "hourly"; OnBootSec = "3min"; RandomizedDelaySec = "2min"; };
      };
    })

    (mkIf cfg.lights.enable {
      systemd.services.noc-lights = service "LIFX schedule" {
        environment.NOC_LIGHTS_STATE = "${stateDir}/lights/state.json";
        serviceConfig.ExecStart = run "lights";
      };
      services.nginx.virtualHosts.${cfg.hostName}.locations = {
        "= /lights".return = "301 /lights/";
        "/lights/" = proxy 8090;
      };
    })

    (mkIf cfg.metrics.enable {
      systemd.services.noc-exporter = service "home-noc Prometheus exporter" {
        serviceConfig.ExecStart = run "exporter";
      };
      services.prometheus = {
        enable = true;
        listenAddress = "127.0.0.1";
        retentionTime = cfg.metrics.retention;
        exporters.snmp = {
          enable = true;
          listenAddress = "127.0.0.1";
          configuration = import ./snmp.nix cfg.metrics.snmpCommunity;
        };
        scrapeConfigs = [
          { job_name = "home-noc"; scrape_interval = "30s"; static_configs = [ { targets = [ "127.0.0.1:9117" ]; } ]; }
          {
            job_name = "snmp";
            scrape_interval = "30s";
            scrape_timeout = "20s";
            metrics_path = "/snmp";
            params = { auth = [ "home" ]; module = [ "interfaces" ]; };
            static_configs = map (h: { targets = [ h.host ]; labels.device = h.name; }) (one "router" ++ (inv.switch or [ ]));
            relabel_configs = [
              { source_labels = [ "__address__" ]; target_label = "__param_target"; }
              { source_labels = [ "__param_target" ]; target_label = "instance"; }
              { target_label = "__address__"; replacement = "127.0.0.1:9116"; }
            ];
          }
        ];
      };
      services.grafana = {
        enable = true;
        settings = {
          server = { http_addr = "0.0.0.0"; http_port = cfg.metrics.port; domain = cfg.hostName; };
          security = {
            secret_key = "$__file{/var/lib/grafana/secret_key}";
            admin_password = "$__file{/var/lib/grafana/admin_password}";
          };
          analytics.reporting_enabled = false;
          "auth.anonymous".enabled = true;      # anyone on the LAN may look; changing things needs the admin login
        };
        provision = {
          enable = true;
          datasources.settings.datasources = [
            { name = "Prometheus"; uid = "home-noc"; type = "prometheus"; url = "http://127.0.0.1:9090"; isDefault = true; }
          ];
          dashboards.settings.providers = [
            {
              name = "home-noc";
              options.path = pkgs.writeTextDir "home-noc.json" (builtins.toJSON (import ./dashboard.nix));
            }
          ];
        };
      };
      systemd.services.grafana.preStart = lib.mkBefore ''
        for secret in secret_key admin_password; do
          if [ ! -s /var/lib/grafana/$secret ]; then
            (umask 077 && ${pkgs.openssl}/bin/openssl rand -hex 32 > /var/lib/grafana/$secret)
          fi
        done
      '';
    })
  ]);
}
