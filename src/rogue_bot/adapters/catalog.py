"""Load the immutable inputs of the scoring and recognition policies once per process."""

import json
from functools import cache
from importlib.resources import files

from rogue_bot.domain.strategy import SkillPolicy


@cache
def policy():
    catalog = files("rogue_bot.domain").joinpath("skills.json")
    return SkillPolicy(json.loads(catalog.read_text(encoding="utf-8")))


def canonical(text):
    return policy().vocabulary.canonical(text)


@cache
def build_catalog():
    return json.loads(
        files("rogue_bot.domain").joinpath("build.json").read_text(encoding="utf-8")
    )
