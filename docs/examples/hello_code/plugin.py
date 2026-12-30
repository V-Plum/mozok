def setup(api):
    limit = int(api.settings.get("max_lights", 20))

    class Lights(api.Engine):
        name = "hello_lights"

        def tick(self):
            on = [s for s in api.ha.states() if s["entity_id"].startswith("light.") and s["state"] == "on"]
            return {"on": len(on)}

    api.engine(Lights, "Лічильник ламп", interval_sec=60)
    api.status("ha", lambda tel: [{
        "id": "hello:lights",
        "title": f"Увімкнено ламп: {(tel.get('hello_lights') or {}).get('on', '…')}",
        "state": "ok",
    }])
    api.check("hello_many", "Забагато світла", "ha", ("hello:many",), "Світла небагато",
              lambda wd, memory, authoritative: many(api, limit))


def many(api, limit):
    n = sum(s["entity_id"].startswith("light.") and s["state"] == "on" for s in api.ha.states())
    return [("hello:many", f"Увімкнено {n} ламп")] if n > limit else []
