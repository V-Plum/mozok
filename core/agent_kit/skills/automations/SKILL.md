---
name: automations
description: How to write, change, test and repair Home Assistant automations, scripts and scenes through Mozok, with known traps. Use whenever the person wants the house to do something by itself, or an automation did not run or ran wrongly.
---

# Automations, scripts and scenes

## Order of work

1. **Look for an existing one.** `mozok_ha_configs` with `kind: automation` and a few words. Changing one is usually better
   than adding a second that fights with it. `mozok_ha_entity` lists what already uses the entity.
2. **Read it whole** with `mozok_ha_config_get`. Saving replaces the full text, so start from what you read.
3. **Check every condition on live data**: `mozok_ha_template` for templates, `mozok_ha_history` for how the trigger
   entity really behaves (does the sensor flicker? how long are the gaps?).
4. **Agree on behaviour** when it is a matter of taste: hours, brightness, delay, what happens on manual control.
5. **Check the draft** with `mozok_ha_config_check`: Mozok's limits, Home Assistant's own validation, the change against the
   current text, and how often the triggers would have fired in the last 3 days. Nothing is written and the person is not
   asked. A trigger that fires 200 times a day or never is a draft to fix, not to save.
6. **Save** with `mozok_ha_config_save`. Mozok validates, shows the person the change, keeps the old version, writes, and
   checks that it loaded. If it did not load, Mozok puts the old version back and tells you.
7. **Confirm from evidence**: the next real run in `mozok_ha_trace`. Do not trigger the automation to test it unless the
   person agreed: tests turn on lights and send messages in a home where people live.

## Shape

Use the current keys: `triggers`, `conditions`, `actions`, and `trigger:` / `action:` inside them.

```json
{
  "alias": "Hall - light on motion at night",
  "description": "Low light for the way to the bathroom.",
  "mode": "restart",
  "triggers": [{"trigger": "state", "entity_id": "binary_sensor.example_motion", "to": "on"}],
  "conditions": [{"condition": "time", "after": "23:00:00", "before": "06:00:00"}],
  "actions": [
    {"action": "light.turn_on", "target": {"entity_id": "light.example"}, "data": {"brightness_pct": 10}},
    {"wait_for_trigger": [{"trigger": "state", "entity_id": "binary_sensor.example_motion", "to": "off", "for": "00:02:00"}],
     "timeout": "00:30:00"},
    {"action": "light.turn_off", "target": {"entity_id": "light.example"}}
  ]
}
```

- `mode`: `single` ignores new triggers while running, `restart` starts over (motion lights), `queued` and `parallel`
  for independent events. A wrong mode is the most common cause of "it sometimes does not work".
- The description says why the automation exists. The next reader needs that more than the what.
- Name entities. An area target also catches devices added later.

## Traps

- **Unquoted time in YAML.** `11:00:00` becomes the number 39600, `09:00:00` stays text. The automation then loads as
  `unavailable`. Always write time as a string.
- **`wait_for_trigger` does not see script variables** in the trigger's own template. It silently never matches. Catch a
  broad event there and compare with your variable afterwards, inside `repeat … until`, with a deadline.
- **A trigger fires on change, not on state.** `to: "on"` does nothing if the entity is already on after a restart. Add
  a `homeassistant` start trigger when the state must be right after a restart.
- **`unavailable` → `on` is a change too.** Add `from: "off"` or `not_from: ["unavailable", "unknown"]`, or a network drop
  at night turns on the lights.
- **`for:` is lost on restart.** Do not rely on long `for:` for anything important.
- **Numeric state fires only when the threshold is crossed.** Add a margin so the value does not flap around it.
- **Renaming an automation's entity id resets its disabled state**: a disabled one comes back enabled. Change the alias only.
- **Saving rewrites the whole `automations.yaml`** in Home Assistant's own format. Hand-written comments in that file are
  lost. If the person edits the file by hand, tell them before the first save.
- If `mozok_ha_config_get` does not know an id from `mozok_ha_configs`, the item lives in a YAML package. Mozok cannot change
  it. Show the person the text and the place to paste it.
- Conditions that call `states()` get text. Write `states('sensor.example') | float(0)`.

## What changed

`mozok_ha_changes` lists every change of automations, scripts and scenes with the time and the author (empty: outside
Mozok) and shows one as a diff. Look there first when something "worked yesterday". The person can put the old text back
in the Mozok window, page Journal.

## When it did not run

1. `mozok_ha_configs`: is it `off` or `unavailable`? For `unavailable`, `mozok_ha_log` has the reason.
2. `mozok_ha_trace`: no run at that time means the trigger did not fire. Check the trigger entity's history.
3. A run that stopped early: open it with `run_id`; the last step shows the failed condition or the error.
4. It ran, but nothing happened: check the device, not the automation.

## What agents may not automate

Locks, gates, garage doors, blinds and other covers, valves, alarms, sirens and mowers. Mozok refuses to save such actions.
Write the text for the person and explain where to paste it in Home Assistant. Reading their state in triggers and
conditions is allowed. See `safety`.
