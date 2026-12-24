# snmp_exporter configuration for the standard interface table, which every managed switch and router has.
let
  index = [ { labelname = "ifIndex"; type = "gauge"; } ];
  # Label every series with the port's name instead of a bare index.
  lookups = [
    { labels = [ "ifIndex" ]; labelname = "ifName"; oid = "1.3.6.1.2.1.31.1.1.1.1"; type = "DisplayString"; }
  ];
  column = name: oid: type: help: { inherit name oid type help lookups; indexes = index; };
in
community: {
  auths.home = { inherit community; version = 2; };
  modules.interfaces = {
    get = [ "1.3.6.1.2.1.1.3.0" ];
    walk = [
      "1.3.6.1.2.1.2.2.1.8"
      "1.3.6.1.2.1.2.2.1.14"
      "1.3.6.1.2.1.2.2.1.20"
      "1.3.6.1.2.1.31.1.1.1.1"
      "1.3.6.1.2.1.31.1.1.1.6"
      "1.3.6.1.2.1.31.1.1.1.10"
      "1.3.6.1.2.1.31.1.1.1.15"
    ];
    metrics = [
      { name = "sysUpTime"; oid = "1.3.6.1.2.1.1.3"; type = "gauge"; help = "Hundredths of a second since the device started."; }
      (column "ifOperStatus" "1.3.6.1.2.1.2.2.1.8" "gauge" "1 if the port is up.")
      (column "ifInErrors" "1.3.6.1.2.1.2.2.1.14" "counter" "Received packets with errors.")
      (column "ifOutErrors" "1.3.6.1.2.1.2.2.1.20" "counter" "Packets that could not be sent because of errors.")
      (column "ifHCInOctets" "1.3.6.1.2.1.31.1.1.1.6" "counter" "Bytes received.")
      (column "ifHCOutOctets" "1.3.6.1.2.1.31.1.1.1.10" "counter" "Bytes sent.")
      (column "ifHighSpeed" "1.3.6.1.2.1.31.1.1.1.15" "gauge" "Link speed in Mbit/s.")
    ];
  };
}
