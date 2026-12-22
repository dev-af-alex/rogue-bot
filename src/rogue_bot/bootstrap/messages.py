"""Shared errors default to English in the CLI and logs. The dashboard keeps Russian."""

import tomllib
from pathlib import Path

with Path(__file__).with_name("messages.toml").open("rb") as source:
    MESSAGES = tomllib.load(source)


class Message:
    def __init__(self, key, **values):
        self.key = key
        self.values = values

    def render(self, language):
        values = {
            name: value.render(language) if isinstance(value, Message) else value
            for name, value in self.values.items()
        }
        return MESSAGES[language][self.key].format(**values)

    def __str__(self):
        return self.render("en")


def error_message(exc):
    if len(exc.args) == 1 and isinstance(exc.args[0], Message):
        return exc.args[0]
    return str(exc)


def panel_error(exc):
    message = error_message(exc)
    return message.render("ru") if isinstance(message, Message) else message
