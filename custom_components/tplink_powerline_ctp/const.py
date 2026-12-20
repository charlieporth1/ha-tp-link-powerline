"""Constants for the TP-Link Powerline integration."""

from homeassistant.const import Platform

DOMAIN = "tplink_powerline_ctp"
MANUFACTURER = "TP-Link"

CONF_INTERFACE = "interface"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_TIMEOUT = "timeout"
CONF_FORCE = "force"
CONF_VLANS = "vlans"

# Value of CONF_VLANS in the forms that scans the whole trunk once.
VLANS_AUTO = "auto"

DEFAULT_SCAN_INTERVAL = 30
DEFAULT_TIMEOUT = 1.0
# Re-run broadcast discovery every N polls to pick up new adapters.
REDISCOVER_EVERY = 10
# Mark an adapter unavailable after this many polls without a reply.
MAX_MISSES = 3

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.TEXT,
]
