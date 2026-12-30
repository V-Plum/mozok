---
name: zigbee-mqtt
description: Diagnosing Zigbee2MQTT, ZHA and MQTT problems - devices offline, unknown states, coordinator drops, pairing. Use before restarting Zigbee2MQTT, the broker or the coordinator.
---

# Zigbee and MQTT

## Step 0: which of the two is it?

**A. Home Assistant says unavailable, Zigbee2MQTT says online.** The radio network is fine. Home Assistant missed the
availability messages, usually after a restart. Reload the MQTT integration (`mozok_restart`, `kind: entry`). States stay
`unknown` until each device next reports. Do not restart Zigbee2MQTT and do not touch the devices.

**B. Zigbee2MQTT itself says offline.** Real loss of contact. Continue below.

## Loss of contact

1. How many, and which? All of them: coordinator, its power or its network cable. One area: a router device there lost
   power, often a lamp switched off at the wall. One device: battery, distance, or the device itself.
2. Zigbee2MQTT's own log files say more than the add-on log, which keeps only the last seconds. Look for the coordinator
   disconnecting and for repeated failed pings, and compare with the day before: some failed pings are normal.
3. A network coordinator (TCP) loses its connection when the host rebuilds its container network, for example when
   Supervisor updates itself. Zigbee2MQTT exits and is started again. This is expected; look at the times.
4. After any restart some mains-powered models stay silent for up to an hour and then return by themselves. Wait before
   you act. Restarting again starts the hour from the beginning.

## New device shows `unknown`

Zigbee2MQTT sends a state before Home Assistant creates the entity, and does not repeat it. Sleeping sensors report again
only on change. Wake the device: short press, open and close, warm the sensor. A restart does not help.

## Rules

- Do not change channel, PAN id or network key of a working network: every device would have to be paired again.
- Do not run "touchlink reset", "force remove" or a coordinator firmware update to try something out. Mozok does not
  install device firmware, and that is on purpose.
- Before a Zigbee2MQTT update back up its data folder: it may lie in the Home Assistant config and be missing from the
  add-on's own backup. Compare the device list before and after.
- In decoupled mode a wall switch does nothing by itself. While Zigbee is down such a room has no light control: say so.
- Interference: Zigbee shares 2.4 GHz with Wi-Fi. Compare the channels before you blame devices.
