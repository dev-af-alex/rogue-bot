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


def verified_cast_delay(latest, view, elapsed):
    return cast_delay(view, fishing.detect(latest, "aiming"), elapsed)


def stale(latest, view, point, series, snapshot, *, profile=RecognitionProfile(), metrics=None):
    screen = view["screen"]
    if series.mode == "daily":
        return daily.stale(latest, view, series)
    if series.mode == "fishing":
        current = fishing.detect(latest, series.phase)
        if not current or current["screen"] != screen:
            return True
        if screen == "aim":
            return True  # Only verified_cast_delay can authorize a timed cast.
        if screen == "tension":
            return current["color"] != view["color"] or pull_ms({**view, **current}) < pull_ms(
                view
            )
        return current != {key: value for key, value in view.items() if key != "exchange"}
    if screen in ENTRY_SCREENS:
        retry = screen == "challenge" and series.selected and view.get("ready_y") is not None
        current = entry_screen(latest, series.level, include_energy=retry)
        if retry and current != view:
            return True
        if screen == "notice":
            return current != view
        expected = CampaignObservation.from_view(view)
        return not expected or not current or CampaignObservation.from_view(current) != expected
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
        return not skill_cards.power_next(latest)
    if screen == "skills" and "power_step" in view:
        return local(latest) != view
    if screen == "anvil" and view.get("shifted"):
        return not screens.higher_anvil(latest)
    if screen == "shop":
        shop = ShopObservation.from_view(view)
        reason = shop.mismatch(local(latest, layout=shop.layout, profile=profile))
        if reason:
            if metrics is not None:
                metrics["shop_rejection"] = reason
            return True
        if view.get("shifted"):
            return False
    if screen == "skills":
        offer = SkillObservation.from_view(view)
        if offer.settled:
            # A third card can arrive after two matching animation frames.
            return not offer.confirmed_by(local(latest, layout=offer.layout, profile=profile))
        if not offer.confirmed_by(
            skill_cards.skill_dialog(latest, series.attempt.skills, offer.layout)
        ):
            return True
        # The standard layout also has a calibrated pixel-change guard below.
        if view.get("shifted"):
            return False
    if screen == "path" and "shop_side" in view and "side" not in view:
        # Dice and arrows can still move while both route cards stay put.
        return shops.shop_path(latest, prefer_shop=series.prefer_shop) != view
    if screen == "miner":
        board = MinerObservation.from_view(view)
        current = (
            minigames.miner_dialog(latest, HIGHER)
            if view.get("shifted")
            else minigames.treasure_miner(latest)
        )
        return (
            not current
            or current.get("screen") != "miner"
            or MinerObservation.from_view(current) != board
        )
    if screen == "minigame" and view.get("game") == "treasure":
        return minigames.treasure_cards(latest) != view
    if screen in {"dice", "claim", "dice_leave"}:
        if view.get("shifted"):
            return minigames.dice_dialog(latest, HIGHER) != view
        now = minigames.dice_battle(latest)
        return not now or now["screen"] != screen or now.get("points") != view.get("points")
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
            if screen == "shop" and metrics is not None:
                metrics["shop_rejection"] = "button"
            return True
        if screen in {"event", "camp", "path"}:
            return changed(snapshot[740:], current[740:])
    different = changed(snapshot, current)
    if different and screen == "shop" and metrics is not None:
        metrics["shop_rejection"] = "image"
    return different
