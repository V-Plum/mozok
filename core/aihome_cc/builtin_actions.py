"""Вбудовані дії ядра. Специфічне для сервісів дому додають плагіни."""
from __future__ import annotations
from .actions import Action, ActionError


def register(facade) -> None:
    def run_watchdog(_params):
        if not facade.run_engine_now("watchdog"):
            raise ActionError("Вартовий ще не стартував.")
        return "Перевірку запущено, стан оновиться за хвилину."

    def telegram_test(_params):
        from .telegram import TelegramError
        try:
            facade.telegram.send("Mozok: тестове сповіщення. Канал працює.")
        except TelegramError as e:
            raise ActionError(str(e))
        return "Тестове сповіщення надіслано."

    reg = facade.actions.register
    reg(Action("telegram.test", "Надіслати тестове", "confirm",
               "У чат Telegram, куди йдуть сповіщення, прийде одне коротке тестове повідомлення. "
               "Його побачать усі учасники чату.",
               telegram_test, target="чат сповіщень у Telegram", params={}))
    reg(Action("watchdog.run_now", "Перевірити зараз", "safe",
               "Позачергова перевірка вартового: Home Assistant, інтеграції та решта ввімкнених перевірок.",
               run_watchdog, params={}))
