"""Rebuild the offline Rogue HQ reference. Never run downloaded JavaScript."""

import html
import json
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

if __package__:
    from .import_skills import write_catalog
else:
    from import_skills import write_catalog

ROOT = Path(__file__).resolve().parents[1] / "src/rogue_bot/domain"
SITE = "https://rogue.desoware.nl/"
RARITIES = "Common Great Rare Epic Legendary Mythic".split()
SOURCES = [
    "assets/js/planner_catalog.js",
    "assets/js/account_catalog.js",
    "guides/runes.html",
    "guides/equipment_awakening.html",
    "guides/definitions.html",
    "guides/skill_links.html",
    "guides/damage_formula.html",
    "guides/turn_order.html",
    "guides/skills.html",
]


def after(text, marker):
    return json.JSONDecoder().raw_decode(text.split(marker, 1)[1].lstrip())[0]


def plain(text):
    return html.unescape(re.sub("<[^>]+>", "", text)).strip()


def rune_curves(body):
    curves = []
    for prefix, ladder in re.findall(r"(.*?)<div class='lad'>(.*?)</div>", body):
        label = prefix.rsplit("<span class='sub'>", 1)[-1]
        rows = re.findall(r"class='r(\d)'>\w+ <b>([-.\d]+)(%?)</b>", ladder)
        if not rows or len(rows) != ladder.count("<i "):
            raise ValueError(f"Unknown rune scale: {ladder}")
        curves.append(
            dict(
                metric=plain(label) or "bonus",
                unit=rows[0][2] or "flat",
                values={RARITIES[int(n) - 1]: float(value) for n, value, _ in rows},
            )
        )
    return curves


def runes_by_id(planner, page):
    result = {}
    for slot, entries in planner.items():
        section = page.split(f'id="s-{slot}-runes"', 1)[1].split("<h2")[0]
        rows = re.findall(r"<tr><td class='k'>([^<]+)(.*?)</td><td>(.*?)</td></tr>", section)
        index = {x["name"].lower(): x for x in entries}
        if len(rows) != len(entries):
            raise ValueError(f"Inconsistent rune count for {slot}")
        for name, info, body in rows:
            name = html.unescape(name)
            item = index.pop(name.lower())
            unique = "UNIQUE" in info
            curves = rune_curves(body)
            if unique != item["unique"] or not (curves or unique):
                raise ValueError(name)
            triggers = re.findall(r"<span class='trig'>(.*?)</span>", body)
            result[item["id"]] = dict(
                name=name,
                slot=slot,
                unique=unique,
                minimum=item["base"],
                maximum=item["max"],
                curves=curves,
                triggers=[plain(t) for t in triggers],
            )
    return result


def equipment(planner, page):
    items = {
        x["id"]: dict(
            name=x["name"], slot=slot, minimum=x["base"], maximum=x["max"], s_tier=x["sTier"]
        )
        for slot, group in planner.items()
        for x in group
    }
    ids = {x["name"]: key for key, x in items.items()}
    for target, source in re.findall(
        r'class="iname">([^<]+)<span class="sub">[^<]+awakened from ([^<]+)', page
    ):
        items[ids[plain(source)]]["awakens_to"] = ids[plain(target)]
    # Standard gear puts the heading and rarity grid on consecutive lines.
    page = page.replace('</div>\n<div class="stgrid">', '</div><div class="stgrid">')
    for line in page.splitlines():
        if not line.startswith(('<div class="side ', "<div class='nh'>")):
            continue
        name = plain(line.split("<b>", 1)[1].split("</b>")[0])
        stats = {}
        for rarity, row in re.findall(r'class="st"><span>(.*?)</span><b>(.*?)</b>', line):
            row = re.sub("<span class='dl(?: q)?'>.*?</span>", "", row)
            stats[rarity] = {}
            for pair in row.split(", "):
                key, value = pair.strip().rsplit(" ", 1)
                stats[rarity][key] = float(value.rstrip("%"))
        if stats:
            items[ids[name]]["stats"] = stats
    items[ids["Sword of lightning"]]["obtainable"] = False
    return items


def gates(page):
    counts = {}
    for element, chips in re.findall(
        r'class="el-\w+">([^<]+)</span>.*?\n<div class="chips">(.*?)</div>', page
    ):
        counts.update(
            {
                plain(name): [element, 1 if "one" in flag else 2]
                for flag, name in re.findall("<i([^>]*)>(.*?)</i>", chips)
            }
        )
    pairs = [
        list(map(plain, re.findall(r'class="n">([^<]+)', line)))
        for line in page.split('id="s-what-each-element-opens"')[0].split('<div class="vs">')[
            1:
        ]
    ]
    exceptions = page.split('id="s-unenforced-rules"')[1].split('id="s-dev-fixes"')[0]
    missing = re.findall(
        r'<td class="k">([^<]+)</td><td class="k">([^<]+)</td></tr>', exceptions
    )
    if len(counts) != 51 or len(pairs) != 8 or any(len(p) != 2 for p in pairs) or not missing:
        raise ValueError("Check skill rules")
    return dict(
        element_counts=counts,
        exclusions=pairs,
        missing_card_links=[list(pair) for pair in missing],
        prerequisites={
            "Meteor": "Flame Strike",
            "Berserk": "Cleave",
            "Steel Cyclone": "Cleave",
            "Thrill of Battle": "Cleave",
        },
        hero_replacements={
            "Corvus": ["Recovery", "Special Concoction"],
            "Draco": ["Enraged Strength", "Burnout"],
            "Illumina": ["Ultimate Shield", "Holy Blessing"],
            "Kitsura": ["Dodge Rate Up", "Spirit Dodge"],
            "Lancelot": ["Hardened", "Shields Up!"],
            "Vallatio": ["Lifesteal", "Transfusion"],
            "Wukong": ["Critical Hit Rate Up", "Weak Point"],
        },
        needs_pet=["Better With Friends", "Special Experiment"],
    )


def effects(lines):
    fields = dict(
        r="rank",
        ms="stats",
        u="tag_bonuses",
        c="casts",
        cm="cast_rates",
        f="triggers",
        a="statuses",
        cv="conversions",
        x="other_bonuses",
        lo="tag_penalties",
        sb="status_bonuses",
        sx="status_resistances",
        ua="ultimates",
        cx="extra_tags",
    )
    result = []
    for line in lines:
        rule = {fields[k]: v for k, v in line.items() if k in fields}
        # Preserve numeric differences even for variants with the same trigger.
        amounts = {
            rank or "base": values
            for rank, text in line["d"]
            if (values := re.findall(r"[+\-]?\d+(?:\.\d+)?%?", plain(text)))
        }
        if amounts:
            rule["amounts"] = amounts
        result.append(rule)
    return result


def damage_rules(formula, turn_order):
    # Curated operations correspond by position to section 1 of the guide.
    steps = """
        crit_roll dodge_roll base hp_guard_and_split tag_damage tag_resistance
        status_bonuses death_mark enemy_kind crit_damage companion_share other_pets
        status_attack_penalty pvp_atk coefficient element_advantage
        defense_bypass defense damage_reduction attacker_cuts pvp_reduction parry
        dmg_boost situational_pool final_boost final_reduction dmg_taken
        tag_taken final_reduction_by_attacker shielded_attacker rounding invincibility
        skill_overrides caps_and_sharing mount_shield_hp thorns_and_lifesteal
    """.split()
    numbers = re.findall(r'<div class="st"><span class="n">(\d+)</span>', formula)
    if (
        list(map(int, numbers)) != list(range(1, len(steps) + 1))
        or "Inside one attack" not in turn_order
    ):
        raise ValueError("Check damage formula stages")
    return dict(
        stages=steps,
        true_damage_skips=[*range(17, 28), 29],
        round_up=["TrueDamage", "heal", "shield", "rage"],
        defense_floor=0.1,
        tag_resistance_floor=0.1,
        skill_ignore_raw_dr_factor=0.5,
        curve_offsets=dict(crit=15, dodge=10, reduction=10, final_reduction=10),
        successive_dodge_factor=0.8,
        whole_percent=[
            "Global ATK%",
            "Global HP%",
            "Global DEF%",
            "Crit Damage %",
            "DMG Boost",
            "Final DMG Boost",
        ],
        situational_additive=[
            "DMG vs Boss",
            "DMG vs >70% HP",
            "DMG vs <40% HP",
            "DMG to Shielded",
        ],
        multiplicative_sources=["tag_damage", "tag_resistance", "status_bonuses", "enemy_kind"],
        crit_rate_display_before_curve=None,
        events="rolls before_attack landing defender_hit attacker_hit damage_taken statuses_rage_count status_applied follow_up after_attack counter combo ultimate".split(),
    )


def shuriken_rules():
    # Card details not encoded by the cast graph. Values follow the indicated variant order.
    return {
        "Shuriken Throw": dict(rounds=2, throws=[1, 2, 2, 3]),
        **{
            name + " Shuriken": dict(rounds=2, throws=[1])
            for name in ("Energizing", "Poison", "Heal", "Wound")
        },
        "Critical Throw": dict(event="weapon_crit", throws=[1, 2]),
        "Ninja Dodge": dict(event="dodge", throws=[2, 3]),
        "Death Lotus": dict(event="after_ultimate", random_throws=5),
        "Shadow Partner": dict(throw_multiplier=2),
        "Quick Throw": dict(cooldown_delta=-1),
        "Thousand Cuts": dict(chance=0.5, target_max_hp_per_turn=0.02, turns=2),
        "Shuricoins": dict(tokens_per_throw=3),
        "Elemental Stars": dict(applies_learned_elemental_weapons=True),
        "Shuriken Mastery": dict(damage_percent=[50, 75]),
        "Fuma Shuriken": dict(every=[4, 3, 3, 3], turn_start=["lv2_plus"]),
        "Deadly Stars": dict(replaces_normal_throws=True, check_exact_attack_triggers=True),
    }


def cards(page, skills):
    category_sections = re.split(r"<h2 class='cat' id='s-([^']+)'", page)[1:]
    result = {}
    for category, section in zip(category_sections[::2], category_sections[1::2], strict=True):
        for card in section.split("<div class='sk r-")[1:]:
            name = plain(card.split("<div class='nm'>")[1].split("<")[0])
            effect = name if name in skills else re.sub(" [23]$", "", name)
            if effect not in skills or name in result:
                raise ValueError(name)
            result[name] = dict(
                category=category,
                rarity=card.split("'")[0],
                effect=effect,
                tree_unlock=">skill tree unlock<" in card,
                levels=re.findall("<span class='lvl [^']+'>([^<]+)", card),
            )
    if len(result) != 212 or not all(v["levels"] for v in result.values()):
        raise ValueError("Check run and expedition cards")
    return result


def attack(data):
    fields = dict(
        n="name",
        tags="tags",
        dt="type",
        hit="hit",
        ig="ignores_def",
        ch="follow_up",
        go="can_trigger",
        ap="applies",
        rm="removes",
        nt="conditional_tags",
    )
    result = {name: data[key] for key, name in fields.items() if key in data}
    if match := re.fullmatch(r"([\d.]+)% of ATK", data["hit"]):
        result["atk_coefficient"] = float(match[1]) / 100
    return result


def build(
    planner_js,
    account,
    rune_page,
    gear_page,
    definitions,
    links,
    formula,
    turn_order,
    run_skills,
):
    if not all("0.671" in page for page in (formula, rune_page)):
        raise ValueError("Review damage and socket rules for the new version")
    planner = after(planner_js, "PLANNER_CATALOG =")
    data = after(definitions, 'id="lookup-data">')
    gear = equipment(planner["gear"], gear_page)
    runes = runes_by_id(planner["runes"], rune_page)
    for item in [*gear.values(), *runes.values()]:
        name = item["name"]
        kind = item["slot"].title()
        if "unique" in item:
            name += f" {kind} Rune"
            kind = "Rune"
        matches = [
            e
            for e in data["things"].values()
            if e["k"] == kind and e["n"].lower() == name.lower()
        ]
        if not matches:
            raise ValueError(name)
        item["effects"] = [line for e in matches for line in effects(e["lines"])]
    # The guide's trigger graph omits intervals and conditions from the gear cards.
    by_name = {item["name"]: item for item in gear.values()}
    for name, ranks in {
        "Katana": {"Rare": dict(rounds=2, throws=1)},
        "Blossom Whisper": {
            "Common": dict(crystal_damage_to_shield=0.05),
            "Rare": dict(rounds=1, throws=1),
            "Legendary": dict(event="weapon_crit", throws=1, ultimate_charge=15),
            "Mythic": dict(crit_rate_per_stack=2, crit_damage_per_stack=4, max_stacks=10),
        },
        "Ninja Ring": {
            "Epic": dict(rounds=3, random_throws=3),
            "Mythic": dict(cooldown_delta=-1),
        },
        "Shadowstep Garb": {"Mythic": dict(throws_when_hit=1, throws_when_dodging=3)},
    }.items():
        by_rank = {e["rank"]: e for e in by_name[name]["effects"]}
        for rank, rule in ranks.items():
            by_rank[rank].update(rule)
    skills = {e["n"]: effects(e["lines"]) for e in data["things"].values() if e["k"] == "Skill"}
    known = json.loads((ROOT / "skills.json").read_text())["skills"]
    if (
        sum("awakens_to" in item for item in gear.values()) != 18
        or sum("stats" in item for item in gear.values()) != 44
    ):
        raise ValueError("Incomplete awakening data")
    if not known.keys() <= skills.keys() or len(gear) != 61 or len(runes) != 92:
        raise ValueError("Incomplete build catalog")
    (ordinary,) = [key for key, move in data["att"].items() if move["n"] == "Shuriken"]
    return dict(
        version="0.671",
        ordinary_shuriken=ordinary,
        sources=[SITE + path for path in SOURCES],
        damage=damage_rules(formula, turn_order),
        shuriken=shuriken_rules(),
        awakening=dict(chapter=40, minimum="Legendary", crystals=60, iron=200, prisms=1),
        sockets=dict(
            chapter=21,
            limits={"Epic": 1, "Legendary": 4, "Mythic": 5},
            merge=5,
            iron=[200, 400, 800, 1200, 2400],
            prisms=[0, 0, 1, 3, 5],
            forge_percent_per_slot=2,
        ),
        stats={k: v["n"].split(", ") for k, v in data["stats"].items() if v["k"] == "Stat"},
        companions={
            kind: [v["name"] for v in after(account, f"AC_{kind.upper()} =").values()]
            for kind in ("pets", "mounts", "sentinels")
        },
        tags={k: v["n"] for k, v in data["tags"].items()},
        tag_stats=sorted(
            {
                data["tags"][tag]["n"]
                + " "
                + ("DMG Multiplier" if bonus == "Base ATK Scaling" else bonus)
                for item in data["things"].values()
                for line in item["lines"]
                for bonus, tag, _ in line.get("u", [])
                if tag != "Lifesteal"
            }
            | {
                v["n"] + " DMG Reduction"
                for v in data["tags"].values()
                if v["res"] and v["n"] not in {"Shield", "Restoration"}
            }
        ),
        statuses={k: v["n"] for k, v in data["st"].items()},
        attacks={k: attack(v) for k, v in data["att"].items()},
        cards=cards(run_skills, skills),
        gear=gear,
        runes=runes,
        skill_rules=gates(links),
        skills=skills,
    )


def load(path):
    if len(sys.argv) > 1:
        return (Path(sys.argv[1]) / Path(path).name).read_text(encoding="utf-8")
    request = Request(
        SITE + path, headers={"User-Agent": "RogueBot/1.1 (offline catalog importer)"}
    )
    with urlopen(request, timeout=30) as response:
        return response.read().decode().replace("\r\n", "\n")


if __name__ == "__main__":
    write_catalog(ROOT / "build.json", build(*(load(path) for path in SOURCES)))
