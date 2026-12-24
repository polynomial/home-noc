# The Grafana dashboard, as data. Three questions: is a cable bad, is a link full, and who is filling it?
let
  source = { type = "prometheus"; uid = "home-noc"; };
  panel = { title, unit, x, y, targets, w ? 12, h ? 9, description ? "" }: {
    inherit title description;
    type = "timeseries";
    datasource = source;
    gridPos = { inherit x y w h; };
    fieldConfig = {
      defaults = { inherit unit; min = 0; custom = { lineWidth = 2; fillOpacity = 8; showPoints = "never"; }; };
      overrides = [ ];
    };
    options = { legend = { displayMode = "table"; placement = "right"; calcs = [ "lastNotNull" "max" ]; }; tooltip = { mode = "multi"; sort = "desc"; }; };
    targets = map (t: t // { datasource = source; }) targets;
  };
  query = refId: expr: legendFormat: { inherit refId expr legendFormat; };
in
{
  uid = "home-noc";
  title = "Home network";
  tags = [ "home-noc" ];
  editable = false;
  schemaVersion = 39;
  refresh = "30s";
  time = { from = "now-6h"; to = "now"; };
  templating.list = [ ];
  panels = [
    (panel {
      title = "Received by port"; unit = "bps"; x = 0; y = 0;
      targets = [ (query "A" "topk(8, rate(ifHCInOctets[2m]) * 8 > 1000)" "{{device}} {{ifName}}") ];
    })
    (panel {
      title = "Sent by port"; unit = "bps"; x = 12; y = 0;
      targets = [ (query "A" "topk(8, rate(ifHCOutOctets[2m]) * 8 > 1000)" "{{device}} {{ifName}}") ];
    })
    (panel {
      title = "Busiest devices"; unit = "bytes"; x = 0; y = 9;
      description = "Bytes over connections that are open right now, from the router's connection table.";
      targets = [ (query "A" "topk(8, noc_client_received_bytes + noc_client_sent_bytes)" "{{device}}") ];
    })
    (panel {
      title = "Port errors per minute"; unit = "short"; x = 12; y = 9;
      description = "Anything above zero for long is usually a bad cable.";
      targets = [ (query "A" "(rate(ifInErrors[5m]) + rate(ifOutErrors[5m])) * 60 > 0" "{{device}} {{ifName}}") ];
    })
    (panel {
      title = "Connections by device"; unit = "short"; x = 0; y = 18;
      targets = [ (query "A" "topk(8, noc_client_connections)" "{{device}}") ];
    })
    (panel {
      title = "Age of the last good backup"; unit = "s"; x = 12; y = 18;
      targets = [ (query "A" "time() - noc_backup_last_success_timestamp_seconds" "{{device}}") ];
    })
  ];
}
