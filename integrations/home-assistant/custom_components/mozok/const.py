"""Constants of the Mozok integration."""

DOMAIN = "mozok"
DEFAULT_PORT = 8788
API = 1  # the contract with Mozok (core/aihome_cc/ha_link.py)

CONF_CA = "ca"
CONF_LEVEL = "level"
CONF_ELSEWHERE = "state_elsewhere"  # MQTT or the Mozok heartbeat already brings the state of Mozok itself
CONF_VOICE = "voice"  # voice requests are turned on in Mozok
CONF_AGENT = "agent"  # who may talk to the agent
AGENT_OFF, AGENT_ADMINS, AGENT_ALL = "off", "admins", "everyone"

# Mozok says goodbye before it stops; silence without a goodbye for this long means it is gone.
LOST_AFTER = 30
GONE_AFTER = 300
ISSUE_GONE = "gone"

RUNNING, STOPPED, ACCESS_OFF, RESTARTING, LOST = "running", "stopped", "access_off", "restarting", "lost"
ON_PURPOSE = (STOPPED, ACCESS_OFF)
