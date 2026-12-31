"""Constants of the Mozok integration."""

DOMAIN = "mozok"
DEFAULT_PORT = 8788
API = 1  # the contract with Mozok (core/aihome_cc/ha_link.py)

CONF_CA = "ca"
CONF_LEVEL = "level"
CONF_MQTT = "mqtt"

# Mozok says goodbye before it stops; silence without a goodbye for this long means it is gone.
GONE_AFTER = 300
ISSUE_GONE = "gone"

RUNNING, STOPPED, RESTARTING, LOST = "running", "stopped", "restarting", "lost"
