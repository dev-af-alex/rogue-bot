import json
from functools import cache
from importlib.resources import files

from rogue_bot.domain.strategy import SkillPolicy


@cache
def policy():
    catalog = files("rogue_bot.domain").joinpath("skills.json")
    return SkillPolicy(json.loads(catalog.read_text(encoding="utf-8")))


def canonical(text):
    return policy().canonical(text)


def update_skills(owned, view, action):
    skills = policy().skills
    if action in skills:
        owned.add(action)
    if view.get("gained") in skills:
        owned.add(view["gained"])
    owned.discard(view.get("lost"))
