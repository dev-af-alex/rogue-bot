import re


def card_choice(title, left, right, a, b, learned=None):
    side = None
    if title == "a moment to rest":
        if (
            (left, right) == ("rest", "eat")
            and a == "restore 100% hp"
            and b == "improve 2 existing skills"
        ):
            side = "right"
    elif title == "the magical book":
        if (
            (left, right) == ("read", "work out instead")
            and a.startswith("learn ")
            and b == "+5% atk / def / max hp"
        ):
            skill = learned
            if skill:
                return {
                    "screen": "event",
                    "side": "right",
                    "learn_side": "left",
                    "learn": skill,
                    "reason": title,
                }
    elif title == "the boiling springs":
        if (
            (left, right) == ("enter hot spring", "leave")
            and a == "gain +5% max hp take -8% hp damage"
            and b == "walk away"
        ):
            side = "right"
    elif title == "another deal with the devil":
        if (
            (left, right) == ("sign", "leave")
            and a == "learn 1 legendary skill forget 2 common skills"
            and b == "walk away"
        ):
            side = "right"
    elif title == "potion maker's new brew":
        if (
            (left, right) == ("green potion", "blue potion")
            and a == "upgrade a random skill"
            and b.replace(" ", "") == "learnacommonskill"
        ):
            side = "left"
    elif title == "the mysterious herb":
        if (
            (left, right) == ("make tea", "eat it")
            and a.replace(" ", "") == "upgradearandomskill"
            and b == "replace a random skill with another skill of a higher rarity"
        ):
            side = "left"
    elif title == "a disorienting vista":
        if (
            (left, right) == ("resist", "gaze")
            and a == "-30% max hp"
            and b.replace(" ", "") == "forgetarandomskill"
        ):
            side = "right"
    elif title == "generous fairy's new blessing":
        if (
            (left, right) == ("special blessing", "regular blessing")
            and a.startswith("replace ")
            and a.replace(" ", "").endswith("witharandomskillofthesamerarity")
            and b.replace(" ", "") == "upgradeaskill"
        ):
            side = "right"
    elif title == "the fairy prince":
        if (
            left == "refuse"
            and right in {"embarass yourself", "embarrass yourself"}
            and a == "get sent to jail"
            and b.replace(" ", "") == "forgetarandomskill"
        ):
            side = "left"
    elif title == "the slime culinarian":
        if (
            (left, right) == ("indulge", "refuse")
            and a == "pay 75 shop tokens receive a random reward"
            and b == "walk away"
        ):
            side = "right"
    elif title == "another abandoned cart":
        if (left, right) == ("grab some coins", "grab many coins") and (
            a == "gain +50 shop tokens" and b == "gain +150 shop tokens lose -25% atk"
        ):
            side = "left"
    elif title == "haunting spirits":
        if (
            (left, right) == ("embrace darkness", "ignore")
            and b == "walk away"
            and a.startswith("lose -40% max hp ")
        ):
            side = "right"
    elif title == "a deal you can refuse":
        if left == "accept" and a.startswith("lose all shop tokens ") and b == "walk away":
            side = "right"
    elif (
        title == "a deal you cannot refuse"
        and (left, right) == ("refuse", "accept")
        and a == "lose all your shop tokens"
        and re.fullmatch(r"all buff tiles become debuff tiles \(\d+ tiles affected\)", b)
    ):
        # Both outcomes are penalties. Keep buffs, as in the recorded run.
        side = "left"
    if side:
        return {"screen": "event", "side": side, "reason": title}


CARD_EVENTS = {
    "a moment to rest",
    "the magical book",
    "the boiling springs",
    "another deal with the devil",
    "potion maker's new brew",
    "the mysterious herb",
    "a disorienting vista",
    "generous fairy's new blessing",
    "the fairy prince",
    "the slime culinarian",
    "another abandoned cart",
    "haunting spirits",
    "a deal you can refuse",
    "a deal you cannot refuse",
}
