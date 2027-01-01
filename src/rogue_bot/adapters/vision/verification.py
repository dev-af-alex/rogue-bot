"""Verify the latest frame before authorizing a planned input."""

import cv2
import numpy as np

from rogue_bot.adapters.vision import (
    combat,
    daily,
    events,
    fishing,
    minigames,
    screens,
    shops,
    skill_cards,
)
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import local
from rogue_bot.domain.fishing import cast_delay, pull_ms
from rogue_bot.domain.layout import HIGHER, RecognitionProfile, layout_of
from rogue_bot.domain.modes import ENTRY_SCREENS
from rogue_bot.domain.observations import (
    CampaignObservation,
    MinerObservation,
    ShopObservation,
    SkillObservation,
)


def preview(frame):
    return cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)


def changed(a, b):
    diff = cv2.absdiff(a, b)
    unchanged = cv2.inRange(diff, (0, 0, 0), (55, 55, 55))
    return (unchanged.size - cv2.countNonZero(unchanged)) / unchanged.size > 0.09


def shop_progress(before, after, action, shifted=False):
    # The balance is rounded above 1000. Compare the stock digit or product names.
    if action == "stat":
        region = np.s_[388:418, 364:386] if shifted else np.s_[420:450, 364:386]
    elif action == "refresh":
        region = np.s_[606:1140, 32:186]
    else:
        return False
    diff = cv2.absdiff(before[region], after[region])
    return (diff.max(axis=2) > 55).mean() > 0.035


def button_changed(before, after, point):
    x, y = [n * 2 for n in point]
    area = np.s_[y - 20 : y + 20, x - 36 : x + 36]
    return changed(before[area], after[area])


def verified_cast_delay(latest, view, elapsed, latency):
    return cast_delay(view, fishing.detect(latest, "aiming"), elapsed, latency)


def stale(latest, view, point, series, snapshot, *, profile=RecognitionProfile(), metrics=None):
    """Boolean compatibility API for callers that only need cancellation."""
    reason = rejection(latest, view, point, series, snapshot, profile=profile)
    if reason and metrics is not None and view["screen"] == "shop":
        metrics["shop_rejection"] = reason
    return reason is not None


def rejection(
    latest, view, point, series, snapshot, *, profile=RecognitionProfile()
) -> str | None:
    """Return the first failed guard. A matching dialog can still need a pixel check."""
    screen = view["screen"]
    if series.mode == "daily":
        return "daily" if daily.stale(latest, view, series) else None
    if series.mode == "fishing":
        return fishing_rejection(latest, view, series.phase)
    if screen in ENTRY_SCREENS:
        return entry_rejection(latest, view, series)
    mismatch = dialog_mismatch(latest, view, point)
    if mismatch is not None:
        return "dialog" if mismatch else None
    if screen == "shop":
        return shop_rejection(latest, view, point, snapshot, profile)
    if screen == "skills":
        return skill_rejection(latest, view, point, snapshot, series, profile)
    if screen == "miner":
        return miner_rejection(latest, view)
    if screen == "path" and "shop_side" in view and "side" not in view:
        # Dice and arrows can still move while both route cards stay put.
        current = shops.shop_path(latest, prefer_shop=series.prefer_shop)
        return "path" if current != view else None
    return pixel_rejection(latest, snapshot, screen, point)


def shop_rejection(latest, view, point, snapshot, profile):
    shop = ShopObservation.from_view(view)
    reason = shop.mismatch(local(latest, layout=shop.layout, profile=profile))
    if reason or view.get("shifted"):
        return reason
    return pixel_rejection(latest, snapshot, "shop", point)


def skill_rejection(latest, view, point, snapshot, series, profile):
    if "power_step" in view:
        return "power_step" if local(latest) != view else None
    offer = SkillObservation.from_view(view)
    if offer.settled:
        # A third card can arrive after two matching animation frames.
        current = local(latest, layout=offer.layout, profile=profile)
        return None if offer.confirmed_by(current) else "cards"
    current = skill_cards.skill_dialog(latest, series.attempt.skills, offer.layout)
    if not offer.confirmed_by(current):
        return "cards"
    if view.get("shifted"):
        return None
    return pixel_rejection(latest, snapshot, "skills", point)


def fishing_rejection(latest, view, phase):
    screen = view["screen"]
    current = fishing.detect(latest, phase)
    if not current or current["screen"] != screen:
        return "screen"
    if screen == "aim":
        return "aim"  # Only verified_cast_delay can authorize a timed cast.
    if screen == "tension":
        if current["color"] != view["color"] or pull_ms({**view, **current}) < pull_ms(view):
            return "tension"
        return None
    expected = {key: value for key, value in view.items() if key != "exchange"}
    return "fishing" if current != expected else None


def entry_rejection(latest, view, series):
    screen = view["screen"]
    retry = screen == "challenge" and series.selected and view.get("ready_y") is not None
    current = entry_screen(latest, series.level, include_energy=retry)
    if retry and current != view:
        return "ready"
    if screen == "notice":
        return "notice" if current != view else None
    expected = CampaignObservation.from_view(view)
    if not expected or not current or CampaignObservation.from_view(current) != expected:
        return "entry"
    return None


def miner_rejection(latest, view):
    current = (
        minigames.miner_dialog(latest, HIGHER)
        if view.get("shifted")
        else minigames.treasure_miner(latest)
    )
    if not current or current.get("screen") != "miner":
        return "screen"
    if MinerObservation.from_view(current) != MinerObservation.from_view(view):
        return "miner"
    return None


def dialog_mismatch(latest, view, point) -> bool | None:
    """An unhandled dialog (None) must fall through to the calibrated pixel guards."""
    screen = view["screen"]
    if screen == "speed":
        return combat.speed_control(latest) != view
    if screen in {"victory", "defeat"} and view.get("shifted"):
        expected = {"screen": screen, "shifted": True}
        return (
            latest[::16, ::16].mean() < 30
            or combat.battle_result(latest, HIGHER) != expected
            or combat.continue_point(latest, HIGHER) != point
        )
    if screen == "revive":
        return combat.revive_offer(latest) != view
    if view.get("game") == "wise_monk":
        return minigames.wise_monk(latest) != view
    if screen == "spin":
        return minigames.lucky_treasure(latest, layout_of(view)) != view
    if screen == "vendor":
        return events.cursed_vendor(latest, layout_of(view)) != view
    if screen == "dismiss" and view.get("reason") == "tap anywhere to claim":
        return minigames.claim_reward(latest) != view
    if screen == "dismiss" and view.get("reason") == "open chest":
        return minigames.chest_prompt(latest, shifted=view.get("shifted", False)) != view
    if screen == "event" and view.get("reason") in {
        "Pay Them",
        "a deal you cannot refuse",
        "the fairy prince",
        "generous fairy's new blessing",
        "a disorienting vista",
    }:
        return local(latest) != view
    if screen == "modifiers":
        return not screens.level_modifiers(latest)
    if screen == "power_next":
        return not skill_cards.power_next(latest, layout_of(view))
    if screen == "anvil" and view.get("shifted"):
        return not screens.higher_anvil(latest)
    if screen == "minigame" and view.get("game") == "treasure":
        return minigames.treasure_cards(latest) != view
    if screen in {"dice", "claim", "dice_leave"}:
        if view.get("shifted"):
            return minigames.dice_dialog(latest, HIGHER) != view
        now = minigames.dice_battle(latest)
        return not now or now["screen"] != screen or now.get("points") != view.get("points")
    return None


def pixel_rejection(latest, snapshot, screen, point):
    current = preview(latest)
    if screen in {
        "popup",
        "event",
        "camp",
        "path",
        "shop",
        "anvil",
        "skills",
        "victory",
        "defeat",
        "minigame",
    }:
        if button_changed(snapshot, current, point):
            return "button"
        if screen in {"event", "camp", "path"}:
            return "image" if changed(snapshot[740:], current[740:]) else None
    return "image" if changed(snapshot, current) else None
