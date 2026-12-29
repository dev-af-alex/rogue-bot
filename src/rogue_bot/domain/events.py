"""Recognize complete pairs of offers before authorizing a choice."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Card:
    label: str
    effect: str

    @property
    def compact(self):
        return self.effect.replace(" ", "")


def rest(left, right):
    return left == Card("rest", "restore 100% hp") and right == Card(
        "eat", "improve 2 existing skills"
    )


def book(left, right):
    return (
        left.label == "read"
        and left.effect.startswith("learn ")
        and right == Card("work out instead", "+5% atk / def / max hp")
    )


def springs(left, right):
    return left == Card(
        "enter hot spring", "gain +5% max hp take -8% hp damage"
    ) and right == Card("leave", "walk away")


def devil(left, right):
    return left == Card(
        "sign", "learn 1 legendary skill forget 2 common skills"
    ) and right == Card("leave", "walk away")


def potion(left, right):
    return (
        left == Card("green potion", "upgrade a random skill")
        and right.label == "blue potion"
        and right.compact == "learnacommonskill"
    )


def herb(left, right):
    return (
        left.label == "make tea"
        and left.compact == "upgradearandomskill"
        and right
        == Card("eat it", "replace a random skill with another skill of a higher rarity")
    )


def vista(left, right):
    return (
        left == Card("resist", "-30% max hp")
        and right.label == "gaze"
        and right.compact == "forgetarandomskill"
    )


def blessing(left, right):
    return (
        left.label == "special blessing"
        and left.effect.startswith("replace ")
        and left.compact.endswith("witharandomskillofthesamerarity")
        and right.label == "regular blessing"
        and right.compact == "upgradeaskill"
    )


def prince(left, right):
    return (
        left == Card("refuse", "get sent to jail")
        and right.label in {"embarass yourself", "embarrass yourself"}
        and right.compact == "forgetarandomskill"
    )


def slime(left, right):
    return left == Card(
        "indulge", "pay 75 shop tokens receive a random reward"
    ) and right == Card("refuse", "walk away")


def cart(left, right):
    return left == Card("grab some coins", "gain +50 shop tokens") and right == Card(
        "grab many coins", "gain +150 shop tokens lose -25% atk"
    )


def spirits(left, right):
    return (
        left.label == "embrace darkness"
        and left.effect.startswith("lose -40% max hp ")
        and right == Card("ignore", "walk away")
    )


def optional_deal(left, right):
    return (
        left.label == "accept"
        and left.effect.startswith("lose all shop tokens ")
        and right.effect == "walk away"
    )


def forced_deal(left, right):
    return (
        left == Card("refuse", "lose all your shop tokens")
        and right.label == "accept"
        and re.fullmatch(
            r"all buff tiles become debuff tiles \(\d+ tiles affected\)", right.effect
        )
    )


CARD_EVENTS = {
    "a moment to rest": (rest, "right"),
    "the magical book": (book, "right"),
    "the boiling springs": (springs, "right"),
    "another deal with the devil": (devil, "right"),
    "potion maker's new brew": (potion, "left"),
    "the mysterious herb": (herb, "left"),
    "a disorienting vista": (vista, "right"),
    "generous fairy's new blessing": (blessing, "right"),
    "the fairy prince": (prince, "left"),
    "the slime culinarian": (slime, "right"),
    "another abandoned cart": (cart, "left"),
    "haunting spirits": (spirits, "right"),
    "a deal you can refuse": (optional_deal, "right"),
    # Preserve the buff tiles at the cost of all shop tokens.
    "a deal you cannot refuse": (forced_deal, "left"),
}


def card_choice(title, left: Card, right: Card, learned=None):
    if title not in CARD_EVENTS:
        return None
    matches, side = CARD_EVENTS[title]
    if not matches(left, right):
        return None
    view = {"screen": "event", "side": side, "reason": title}
    if title == "the magical book":
        if not learned:
            return None
        view.update(learn_side="left", learn=learned)
    return view


def kidnapped_choice(labels, loss, cost, balance):
    if (
        labels == ("Escape", "Pay Them")
        and loss.split() == ["-25%", "Max", "HP"]
        and cost.split() == ["Lose", "100", "Shop", "Tokens"]
        and balance.isdecimal()
        and int(balance) >= 100
    ):
        return dict(screen="event", side="right", reason="Pay Them", tokens=int(balance))
    return None
