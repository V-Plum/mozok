---
name: diagnostics
description: How to find out why something in the home does not work - unavailable devices, silent integrations, missing history, wrong data, slow system. Use when the person reports a fault or Mozok shows a problem.
---

# Finding the cause

Diagnose first, restart later. A restart hides evidence, and it breaks Zigbee and cameras for minutes.

## First five minutes

1. `mozok_state` and `mozok_checks_list`: what is already known. `mozok_journal`: what was changed or restarted lately.
2. **Scope.** One device, one integration, one room, or everything? List what is `unavailable` with
   `mozok_ha_states` (`state: unavailable`) and look for what these have in common: integration, hub, power line, Wi-Fi.
3. **Time.** `mozok_ha_history` of two or three affected entities. The same second for all means a shared cause.
4. `mozok_ha_log` with the integration name around that time.
5. Compare with yesterday. Many "errors" in a log are the normal background of this home.

State a cause only when one fact confirms it and nothing contradicts it. Otherwise give the best guess and the check that
would settle it.

## Typical patterns

| What you see | Usual cause | What to do |
|---|---|---|
| All entities of one integration unavailable | service down, expired login, changed address | log, then `mozok_restart` with `kind: entry` |
| Integration loaded, but events stopped | a cloud stream dropped silently after an internet failure | compare `updated` with real life, reload the entry |
| Many Zigbee devices offline | coordinator or MQTT, not the devices | skill `zigbee-mqtt`, before any restart |
| New sensor stays `unknown` | no value since it was added | wake it up: press, breathe on it, open it |
| Wi-Fi devices drop in one part of the house | access point, channel, weak signal | skill `network`: `net_client` names the reason |
| No history for an entity | excluded from the recorder, on purpose or not | ask before "fixing" it |
| Statistics broken after a rename | history is tied to the entity id | tell the person before renaming, not after |
| Automation `unavailable` | text did not load | skill `automations` |

A check that a process exists does not prove it works. Check the function: did the message arrive, did the picture update,
is the last record recent.

## Fixing

- Smallest step first: reload one integration, then restart one add-on, then Home Assistant, then the host.
- Ask for one thing at a time, and check after each. Two changes at once teach nothing.
- If the fault can return, propose a repair that runs by itself. A notification about a fault that could have been
  repaired automatically is the second choice.
- Write down what was wrong and what helped, where the person keeps such notes.

## Never

- Delete history, statistics or a database to free space or "start clean" without a separate, explicit yes. Such data
  cannot be measured again.
- Remove one entity of an MQTT device from the registry: with device-based discovery Home Assistant can drop the whole
  device. Remove it at the source that publishes it.
- Re-pair a device as the first step. It loses its name, area and place in automations.
