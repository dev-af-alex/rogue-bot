"""Local campaign detector order. Each detector returns a view or defers to the next."""

import re

from rogue_bot.adapters.vision import (
    combat,
    events,
    minigames,
    ocr,
    pixels,
    shops,
    skill_cards,
)
from rogue_bot.adapters.vision.ocr import crop
from rogue_bot.domain.layout import HIGHER, STANDARD, RecognitionProfile


def home_chapter(frame):
    if ocr.read(frame, (90, 551, 191, 583), 0).upper() != "START":
        return None
    title = ocr.read(frame, (74, 179, 247, 205))
    if ("-" in title and any(c.isdigit() for c in title)) or re.fullmatch(
        r"\d{1,3}\. [A-Za-z' ]+ [IVXLCDM]+", title
    ):
        return {"chapter": title}
    # In the seasonal layout the usual title row shows the roll record.
    title = ocr.read(frame, (74, 143, 247, 170))
    if re.fullmatch(r"\d{1,3}(?:-\d{1,3})?\. [A-Za-z' ]+ [IVXLCDM]+", title):
        return {"chapter": title, "shifted": True}
    return None


def level_modifiers(frame):
    # The purple title and the green button stay bright over a darkened map.
    b, g, r = frame[245 * 4, 45 * 4]
    if not (b > 110 and g < 85 and r < 120):
        return False
    b, g, r = frame[537 * 4, 98 * 4]
    if not (b < 90 and g > 185 and r > 150):
        return False
    return (
        ocr.read(frame, (67, 232, 249, 262)) == "Level Modifiers"
        and ocr.read(frame, (93, 525, 224, 556)) == "Continue"
    )


def quick_dialog(frame, retry_owned, layout=STANDARD):
    if offer := skill_cards.skill_dialog(frame, retry_owned, layout, quick=True):
        return offer
    if (
        pixels.near(frame, 40, 378, [79, 47, 59])
        and pixels.near(frame, 271, 377, [79, 47, 59])
        and pixels.near(frame, 193, 521, [140, 68, 87])
        and "moment" in ocr.read(frame, (4, 360, 315, 395)).lower()
        and "train" in ocr.read(frame, (175, 470, 252, 502), 0).lower()
    ):
        return {"screen": "camp"}
    return None


def loading_visible(frame):
    # A partially uncovered menu can be bright around the dark loading label.
    box = (95, 332, 223, 364)
    region = crop(frame, box)[::4, ::4]
    return (
        (region.max(axis=2) < 40).mean() > 0.4
        and (region.min(axis=2) > 180).mean() > 0.02
        and ocr.read(frame, box).rstrip(".").casefold() == "loading"
    )


def local(
    frame, *, prefer_shop=False, retry_owned=None, layout=None, profile=RecognitionProfile()
):
    layout = layout or profile.layout
    revive = combat.revive_offer(frame)
    if revive:
        return revive
    if minigames.claim_visible(frame) and (claim := minigames.claim_reward(frame)):
        return claim
    if speed := combat.speed_control(frame):
        return speed
    if combat.automatic_play(frame):
        return {"screen": "wait"}
    crown = combat.victory_crown(frame)
    if crown and frame[1400::16, ::16].mean() < 25:
        return {"screen": "wait", "reason": "victory animation"}
    # A silver price icon and both footer labels identify the shop without
    # running OCR for unrelated map banners and minigames on every purchase.
    for candidate in layout.candidates():
        offset = candidate.shop
        if shops.silver_shop_layout(frame, offset):
            return shops.shop(frame, candidate, profile) or shops.shop(
                pixels.resample(frame), candidate, profile
            )
    dialog = quick_dialog(frame, retry_owned, layout)
    if dialog:
        return dialog
    cards = minigames.treasure_cards(frame)
    if cards:
        return cards
    for candidate in layout.candidates():
        if vendor := events.cursed_vendor(frame, candidate):
            return vendor
    if level_modifiers(frame):
        return {"screen": "modifiers"}
    # Loading can leave the previous result and its buttons visible but dim.
    if loading_visible(frame):
        return {"screen": "wait", "reason": "loading"}
    if shops.enabled(frame, 99, 568) or crop(frame, (95, 556, 188, 590))[:, :, 2].mean() > 180:
        chapter = home_chapter(frame)
        if chapter:
            return {"screen": "home", **chapter}
    if frame[-500::20, ::20].mean() < 12 and frame[0:500:20, ::20].mean() < 12:
        # Lucky Treasure dims the whole board behind the claim dialog.
        return minigames.claim_reward(frame) or {"screen": "wait"}
    return board_screen(frame, prefer_shop, retry_owned, crown, layout, profile)


def higher_anvil(frame):
    return (
        ocr.read(frame, HIGHER.dialog(40, 56, 279, 90)) == "Blacksmith's Anvil"
        and ocr.read(frame, HIGHER.dialog(49, 611, 149, 652)) == "Take"
    )


def board_screen(
    frame, prefer_shop, retry_owned, crown, layout=STANDARD, profile=RecognitionProfile()
):
    dice = combat.dice_state(frame)
    if dice and (
        "30" in ocr.read(frame, (0, 378, 46, 403))
        or re.fullmatch(r"\d{1,2}/30", ocr.read(frame, HIGHER.dialog(0, 378, 46, 403)))
    ):
        return {"screen": dice}
    path = shops.shop_path(frame, prefer_shop=prefer_shop)
    if path:
        return path
    if combat.moving_on_board(frame):
        return {"screen": "retry", "reason": "moving"}
    banner = ocr.read(frame, (76, 73, 242, 93))
    if combat.waiting_banner(banner):
        return {"screen": "wait"}
    # The intro fades over the fully lit board, sometimes for several frames.
    if "Survive 30 Rolls" in ocr.read(frame, (76, 145, 242, 174), 0):
        return {"screen": "wait", "reason": "intro"}
    for candidate in layout.candidates():
        if board := minigames.miner_dialog(frame, candidate):
            return board
    if combat.waiting_banner(ocr.read(frame, (80, 489, 235, 515))):
        return {"screen": "wait"}
    for candidate in layout.candidates():
        if chest := minigames.chest_prompt(frame, shifted=candidate == HIGHER):
            return chest
    for candidate in layout.candidates():
        if battle := minigames.dice_dialog(frame, candidate):
            return battle
    if ocr.read(frame, (80, 88, 235, 146), 0) == "SHOP":
        return shops.shop(frame, profile=profile) or shops.shop(
            pixels.resample(frame), profile=profile
        )

    if (
        "Anvil" in ocr.read(frame, (40, 56, 279, 90))
        and ocr.read(frame, (49, 611, 149, 652)) == "Take"
    ):
        return {"screen": "anvil"}
    if higher_anvil(frame):
        return {"screen": "anvil", "shifted": True}
    result = minigames.reward(frame)
    if result:
        return result
    for candidate in layout.candidates():
        outcome = combat.battle_result(frame, candidate)
        if crown and (not outcome or outcome["screen"] == "retry"):
            outcome = combat.battle_result(pixels.resample(frame), candidate) or outcome
        if outcome:
            return outcome
    if monk := minigames.wise_monk(frame):
        return monk
    for candidate in layout.candidates():
        if skill_cards.power_next(frame, candidate):
            return candidate.mark({"screen": "power_next"})
    for candidate in layout.candidates():
        if treasure := minigames.lucky_treasure(frame, candidate):
            return treasure
    if offer := skill_cards.skill_dialog(frame, retry_owned, layout):
        return offer
    for candidate in layout.candidates():
        dy = candidate.skills
        if ocr.read(frame, (50, 145 - dy, 264, 180 - dy)).upper() == "POWER UP!":
            return skill_cards.skill_offer(frame, "POWER UP!", layout=candidate, raised=True)
    return events.event_screen(frame, dice)
