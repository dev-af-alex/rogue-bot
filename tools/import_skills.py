"""Extract factual run skill metadata from the public Rogue HQ catalogue."""

import html
import json
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from rogue_bot.domain.strategy import normalize

URL = "https://rogue.desoware.nl/assets/js/skills_catalog.js"


EFFECTS_URL = "https://rogue.desoware.nl/guides/status_effects.html"


def effect_sources(page, skills):
    sources = {}
    for entry in page.split("<div class='se'"):
        match = re.match(
            r' data-s="(burn|poison|chill|wound) (?:a status effect|taking damage)',
            entry,
        )
        if not match:
            continue
        description = html.unescape(re.sub("<[^>]+>", " ", entry))
        _, separator, applied = description.partition("From:")
        if not separator:
            raise ValueError(f"Missing sources for {match[1]}")
        applied = re.sub(r" and \d+ more ", ", ", applied)
        names = {name.strip() for name in applied.split(",")}
        sources[match[1]] = sorted(names.intersection(skills))
    if len(sources) != 4 or not all(sources.values()):
        raise ValueError("Incomplete status table")
    return sources


def parse(source):
    version = re.search(r'SKILLS_VERSION = "(\w+)"', source)
    if not version:
        raise ValueError("Missing skill catalog version")
    skills = {}
    names = {}
    for match in re.finditer(r"\{ name: .*?\n *\}", source, re.S):
        entry = match.group()
        fields = dict(re.findall(r'(\w+): "([^"]*)"', entry))
        for field in ("name", "category", "rarity", "code"):
            if not fields.get(field):
                raise ValueError(f"Missing {field} in skill {fields.get('name', '?')}")
        name = fields["name"]
        key = normalize(name)
        if not key or key in names:
            raise ValueError(
                f"Invalid or duplicate skill: {name!r} (previous: {names.get(key)!r})"
            )
        names[key] = name
        skills[name] = {key: fields[key] for key in ("category", "rarity", "code")}
        skills[name]["levels"] = [key for key in fields if key.startswith("lv")]
    if len(skills) != source.count("{ name:") or "Fragile Cold" not in skills:
        raise ValueError("Incomplete Rogue HQ catalog")
    return {"source": URL, "version": version[1], "skills": skills}


def write_catalog(target, catalog):
    content = json.dumps(catalog, indent=2) + "\n"
    with NamedTemporaryFile(dir=target.parent, delete=False) as pending:
        temporary = Path(pending.name)
    try:
        temporary.write_text(content, encoding="utf-8", newline="\n")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    source = (
        Path(sys.argv[1]).read_text()
        if len(sys.argv) > 1
        else urlopen(URL, timeout=20).read().decode()
    )
    catalog = parse(source)
    page = (
        Path(sys.argv[2]).read_text()
        if len(sys.argv) > 2
        else urlopen(EFFECTS_URL, timeout=20).read().decode()
    )
    catalog["status_source"] = EFFECTS_URL
    catalog["sources"] = effect_sources(page, catalog["skills"])
    write_catalog(
        Path(__file__).resolve().parents[1] / "src/rogue_bot/domain/skills.json", catalog
    )
    print(len(catalog["skills"]), "skills")
