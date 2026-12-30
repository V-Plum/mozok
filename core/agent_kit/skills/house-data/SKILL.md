---
name: house-data
description: Mozok's house model (floors, zones, roles, risk) and its behaviour store (what happened in the home over weeks). Use for questions about habits, patterns, energy or sensor coverage, and for keeping the model in step with the home.
---

# House model and behaviour data

Both are optional. If `mozok_data_model` or `mozok_data_store` says there is none, use Home Assistant's own history and say so.

## The model

`mozok_data_model` gives floors and zones with their type and risk; `mozok_data_model_zone` one zone with its devices;
`mozok_data_model_entities` searches by text, zone or role.

- The model says what an entity is **for** (motion, opening, light, energy). Home Assistant says only what it is.
- The generator rewrites devices and entities from Home Assistant's registries. Risks, zone types and notes written by a
  person are kept. Put facts that cannot be derived there, not into generated fields.
- An entity without an area in Home Assistant does not reach the model, and the collector then skips it. A sensor that
  works but has no records usually needs an area, not a repair.
- Regeneration needs a yes. Look at the differences first and say what will change.

## The behaviour store

`mozok_data_store` for size and integrity, `mozok_data_collector` for what is being recorded and why events are dropped,
`mozok_data_slice` for counts by role, zone, entity or hour, `mozok_data_heat` for hours of each day.

- Start from coverage: which zones have sensors at all? "Nobody was in the room" and "the room has no sensor" look alike.
- Look for gaps before you compare days. A pause of the collector or a restart is not a quiet evening.
- "B follows A" is a hypothesis. First check whether an automation already does it, or whether both come from one device.
- Two weeks is the least for a habit. Separate weekdays from weekends, and watch the clock change.
- Name the period and the number of cases with every conclusion.

## Privacy

This is a record of people's lives. Use it to make the house better, not to report on residents. Do not suggest that
anyone turn on phone tracking. Do not send this data to outside services, and do not quote one person's movements to
another unless the owner asks for exactly that.

History cannot be collected again. Never delete, shorten or "compact" it to free space. A guard for low disk space may
pause recording; it may not erase.
