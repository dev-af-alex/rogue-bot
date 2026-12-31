"""User files and validated defaults shared by the CLI and the local panel."""

import os
import sys
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rogue_bot.bootstrap.messages import CATALOGS, Message
from rogue_bot.domain.modes import DEFAULT_LEVEL, MODES

Retention = Literal["context", "all", "decisions"]
Capture = Literal["adb", "scrcpy", "grpc", "grpc-rgb"]


def data_dir():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "RogueBot"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return (base if base.is_absolute() else Path.home() / ".local/share") / "rogue-bot"


def series_root():
    return data_dir() / "series"


def is_portable():
    return os.name == "nt" and getattr(sys, "frozen", False)


def install_dir():
    return Path(sys.executable).parent if is_portable() else Path(__file__).resolve().parents[3]


class SeriesDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    frames: Retention = "context"
    context_seconds: int = Field(default=12, ge=1, le=60)
    runs: int = Field(default=1, ge=1, le=999)
    level: int = Field(default=DEFAULT_LEVEL, ge=1, le=999)


class Defaults(SeriesDefaults):
    language: str = "auto"
    capture: Capture = "scrcpy"
    ocr: Literal["auto", "cli", "native"] = "auto"
    codex_model: str = ""
    codex_effort: Literal["low", "medium", "high"] = "low"
    codex_timeout: int = Field(default=75, ge=1, le=300)

    @field_validator("language")
    @classmethod
    def supported_language(cls, value):
        if value != "auto" and value not in CATALOGS:
            raise ValueError("Unsupported dashboard language")
        return value


class Options(SeriesDefaults):
    model_config = ConfigDict(frozen=True)
    mode: str
    join: bool = False
    release_rare: bool = False
    bait_limit: int | None = Field(default=None, ge=1, le=999)
    local_only: bool = True

    @model_validator(mode="after")
    def activity_options(self):
        if self.mode == "daily" and (self.join or not self.local_only or self.runs != 1):
            raise ValueError("Daily Routine requires one local pass from home")
        if self.release_rare and self.mode != "fishing":
            raise ValueError("Rare release requires Fishing Journey")
        if self.bait_limit is not None and self.mode != "fishing":
            raise ValueError("Bait limit requires Fishing Journey")
        if self.mode == "fishing" and (self.join or not self.local_only):
            raise ValueError("Fishing Journey requires local play and a fresh cast")
        return self

    @field_validator("mode")
    @classmethod
    def known_mode(cls, value):
        if value not in MODES:
            raise ValueError("Invalid mode")
        return value


def defaults(**overrides):
    path = data_dir() / "config.toml"
    try:
        values = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        for key, field in Defaults.model_fields.items():
            value = os.getenv("ROGUE_" + key.upper())
            if value is not None:
                values[key] = int(value) if field.annotation is int else value
        values.update({k: v for k, v in overrides.items() if v is not None})
        return Defaults(**values)
    except ValueError as exc:
        raise ValueError(Message("config", path=path, error=str(exc))) from exc
