"""Shared skill vocabulary and inventory updates for journal readers."""

from rogue_bot.adapters.catalog import canonical as canonical
from rogue_bot.adapters.catalog import policy as policy


def update_skills(owned, view, action):
    policy().update_owned(owned, view, action)
