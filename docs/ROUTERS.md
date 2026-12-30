# Роутери Mozok

Mozok працює з будь-яким роутером через один договір — клас `Router` (`core/aihome_cc/routers/base.py`). Провайдер знає, як
увійти в роутер і прочитати його стан. Нагляд, розбір обривів, сторінка «Мережа», інструменти агентів і межі безпеки спільні.

| Роутер | Стан | Чим читається |
|---|---|---|
| UniFi (UniFi OS) | готово, перевірено на UDM Pro SE | локальний API контролера |
| UniFi Network на окремому комп'ютері | написано, наживо не перевірено | той самий API без UniFi OS |
| Asus (AsusWRT, Merlin) | заплановано | бібліотека [asusrouter](https://pypi.org/project/asusrouter/) |
| TP-Link домашні (Archer, Deco) | заплановано | бібліотека [tplinkrouterc6u](https://github.com/AlexandrErohin/TP-Link-Archer-C6U) |
| TP-Link Omada | заплановано | [Omada Open API](https://support.omadanetworks.com/en/document/139218/) |

## Свій провайдер

Плагін із кодом ([PLUGINS.md](PLUGINS.md)) або файл у `routers/`. Найменший варіант:

```python
def setup(api):
    class MyRouter(api.Router):
        id = "myrouter"
        title = "Мій роутер"
        fields = ("password",)            # або ("user", "password")
        caps = frozenset(("wan",))        # лише те, що справді вміє
        hint = "Пароль — той самий, що й на сторінці роутера."

        def probe(self):                  # увійти й назвати себе
            return {"name": "Archer", "model": "C6", "version": "1.2"}

        def snapshot(self):               # стан зараз
            return {"devices": [...], "clients": [...], "wan": [...]}

    api.router(MyRouter)
```

Поля знімка описано на початку `base.py`. Правила:

- Невідоме значення — `None`. Вигадане значення дає хибний розбір.
- Клієнт і пристрій мають `id` — MAC малими літерами з двокрапками (`routers.base.mac`).
- Помилки — `RouterError` з текстом для людини, без паролів. Відмова у вході — `RouterAuth`; після неї той самий пароль
  вдруге не надсилати, інакше роутер заблокує вхід.
- Запити — через `self.http`: він звіряє сертифікат і не йде за переспрямуваннями. Якщо бібліотека має власний клієнт,
  перевіряйте сертифікат самі.
- Є роутери, що тримають лише один сеанс: вхід Mozok викине людину зі сторінки роутера. Напишіть про це в `hint`.
- Методи, оголошені в `caps`, обов'язкові; договір перевіряється під час реєстрації (`routers.check`).
- Знімок беруть раз на 2 хвилини й коли відкрито сторінку. Дорогі запити кешуйте.

| Можливість | Метод | Що дає |
|---|---|---|
| `wan`, `radios`, `ports` | — | поля знімка, які роутер справді заповнює |
| `events` | `events(hours, client, kinds)` | журнал роутера; без нього Mozok складає історію сам |
| `client_reconnect` | `client_reconnect(client)` | кнопка й запит агента |
| `client_pin` | `client_pin(client, device)` | закріплення за точкою |
| `radio_set` | `radio_set(device, band, change)` | потужність, канал, поріг; повертає попередні налаштування |
| `port_cycle` | `port_cycle(device, port)` | перезапуск живлення порту |
| `device_restart` | `device_restart(device)` | перезапуск точки чи комутатора, лише з вікна |
