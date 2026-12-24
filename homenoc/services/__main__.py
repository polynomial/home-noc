"""`noc-service NAME`: run one of the long-lived services. The NixOS module starts these."""

import importlib
import sys

SERVICES = {
    "dashboard": "homenoc.services.dashboard", "exporter": "homenoc.services.exporter", "lights": "homenoc.lights.service",
    "ups_power": "homenoc.services.ups_power", "wifi_survey": "homenoc.services.wifi_survey",
}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in SERVICES:
        sys.exit(f"usage: noc-service {{{','.join(SERVICES)}}}")
    importlib.import_module(SERVICES[sys.argv[1]]).main()


if __name__ == "__main__":
    main()
