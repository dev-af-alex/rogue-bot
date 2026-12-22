"""Local catalogs shared by the dashboard and English CLI diagnostics."""

import tomllib
from pathlib import Path

LOCALES = Path(__file__).resolve().parents[1] / "locales"
CATALOGS = {
    path.stem: tomllib.loads(path.read_text(encoding="utf-8"))
    for path in sorted(LOCALES.glob("*.toml"))
}


class Message:
    def __init__(self, key, **values):
        self.key = key
        self.values = values

    def __str__(self):
        return CATALOGS["en"]["errors"][self.key].format(**self.values)

    def payload(self):
        params = {
            name: value.payload() if isinstance(value, Message) else value
            for name, value in self.values.items()
        }
        return {"key": f"errors.{self.key}", "params": params}


def error_message(exc):
    if len(exc.args) == 1 and isinstance(exc.args[0], Message):
        return exc.args[0]
    return str(exc)


def panel_error(exc):
    message = error_message(exc)
    if isinstance(message, Message):
        return message.payload()
    return Message("technical", detail=message).payload()
