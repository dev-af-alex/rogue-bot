import re
from difflib import get_close_matches

# Budget for one legendary skill or two common skills.
SHOP_PATH_TOKENS = 190
MIN_OPTIONAL_SKILL_SCORE = 70
BONUS = {
    "Opportunist": "wound",
    "Corrosion": "poison",
    "Pyromania": "burn",
    "Fragile Cold": "chill",
}
CHARGE = {
    "Ultimate Mastery",
    "Energetic",
    "Critical Energy",
    "Adrenaline Rush",
    "Energizing Current",
    "Special Concoction",
}
CRIT = {
    "Critical Hit Rate Up",
    "Critical Hit Damage Up",
    "Critical Mastery",
    "Combo Mastery",
    "Combo Rate Up",
    "Master of War",
    "Enhanced Combo",
    "Follow-up Strike",
    "Frostbite",
}


def normalize(name):
    base = re.split(r"\blv\.?\s*\d", name.lower())[0]
    return re.sub("[^a-z]", "", base)


class SkillNames:
    def __init__(self, names):
        self.names = {normalize(name): name for name in names}

    def canonical(self, text):
        key = normalize(text)
        if key in self.names:
            return self.names[key]
        matches = get_close_matches(key, self.names, n=1, cutoff=0.83)
        return self.names[matches[0]] if matches else None


class SkillPolicy:
    def __init__(self, catalog):
        self.skills = catalog["skills"]
        self.vocabulary = SkillNames(self.skills)
        # Conditional conversions cannot establish the first source on their own.
        self.sources = {
            effect: set(names) - {"Elemental Stars", "Envenom", "Burning Rage"}
            for effect, names in catalog["sources"].items()
        }

    @property
    def names(self):
        return self.vocabulary.names

    def canonical(self, text):
        return self.vocabulary.canonical(text)

    def score(self, name, owned):
        category = self.skills[name]["category"]
        if name in {
            "Exoplating",
            "Glass Cannon",
            "Burning Rage",
            "Deadly Stars",
            "Skilled Fighter",
        }:
            return -1
        if name in BONUS or name == "Affliction Affection":
            return 110 if name in BONUS and owned & self.sources[BONUS[name]] else 100
        shuriken = category == "Shuriken"
        for effect, sources in self.sources.items():
            needs = (
                any(BONUS.get(skill) == effect for skill in owned)
                or "Affliction Affection" in owned
            )
            if needs and name in sources and not owned & sources:
                return 95 if shuriken else 90
        if shuriken:
            return {
                "Energizing Shuriken": 85,
                "Shadow Partner": 84,
                "Critical Throw": 83,
                "Death Lotus": 82,
                "Shuricoins": 75,
            }.get(name, 80)
        if name in CHARGE:
            return 70
        if name in CRIT:
            return 60
        if category == "Ice":
            return 50
        if name in {"Steady Growth", "Heroism", "Feast", "Gigantify", "Beefcake"}:
            return 40
        if name in {"Resurrection", "Ramping Power", "Weapon Mastery", "Undying"}:
            return 35
        return {"Mythic": 25, "Legendary": 20}.get(self.skills[name]["rarity"], 10)

    def update_owned(self, owned, view, action):
        if action in self.skills:
            owned.add(action)
        if view.get("gained") in self.skills:
            owned.add(view["gained"])
        owned.discard(view.get("lost"))

    def worth_taking(self, name, owned):
        return self.score(name, owned) >= MIN_OPTIONAL_SKILL_SCORE

    def choose(self, options, owned):
        return max(options, key=lambda name: self.score(name, owned), default=None)

    def shop_action(self, available, owned, stat, can_refresh):
        best = self.choose(available, owned)
        if best and self.worth_taking(best, owned):
            return best
        if stat in ("HP", "ATK"):
            return "stat"
        return "refresh" if can_refresh else "exit"


SHOP_MAPS = {"elysium", "elisium", "ancient waterway", "ansient waterway"}


def always_take_shop(map_name):
    return " ".join((map_name or "").casefold().split()) in SHOP_MAPS


def shop_or_camp(shop_side, tokens):
    if tokens >= SHOP_PATH_TOKENS:
        return shop_side
    return "right" if shop_side == "left" else "left"


def vendor_side(left, right):
    """Avoid tripping and enemy initiative, then preserve HP and free revives."""
    # When forced to pick between these two contracts, keep basic attacks.
    penalties = [" ".join(s.lower().split()).rstrip(".") for s in (left, right)]
    initiative = "enemies will always act first"
    if set(penalties) == {
        "50% chance to trip and take damage instead of basic attacking",
        initiative,
    }:
        return "left" if penalties[0] == initiative else "right"
    choices = []
    for side, text in (("left", left), ("right", right)):
        words = re.findall(r"[a-z]+", text.lower())
        if len(words) < 2:
            return None
        curse = " ".join(words)
        if re.search(r"\btrip(?:s|ped|ping)?\b", curse):
            continue
        if "first" in words and (
            re.search(r"\b(?:enem(?:y|ies)|foes?|opponents?)\b", curse)
            or re.search(r"\b(?:attacks?|moves?|acts?|go|goes) first\b", curse)
        ):
            continue
        choices.append((("hp" in words or "health" in words, "reviv" in curse), side))
    return min(choices)[1] if choices else None
