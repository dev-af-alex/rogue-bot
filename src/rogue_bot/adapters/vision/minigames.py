"""Dice Battle, Treasure Miner, rewards and spin dialogs."""

import re

import cv2

from rogue_bot.adapters.catalog import canonical
from rogue_bot.adapters.vision import miner, ocr, pixels
from rogue_bot.adapters.vision.ocr import crop
from rogue_bot.application.miner import choose_tile
from rogue_bot.domain.layout import HIGHER, STANDARD
from rogue_bot.domain.miner import MineReading


def dice_dialog(frame, layout=STANDARD):
    if "Dice Battle" not in ocr.read(frame, layout.dialog(70, 43, 245, 80)):
        return None
    view = dice_battle(frame, layout)
    if view and layout.center and view["screen"] != "wait":
        view["shifted"] = True
    return view


def dice_battle(frame, layout=STANDARD):
    # The left control becomes CLAIM on the first win. Ignore the rematch offer.
    button = ocr.read(frame, layout.dialog(46, 642, 140, 677)).upper()
    if "CLAIM" in button:
        return {"screen": "claim"}
    if "STAND" not in button:
        if ocr.read(frame, layout.dialog(108, 644, 205, 680)).lower() == "leave":
            return {"screen": "dice_leave"}
        # During the opponent's turn the controls disappear.
        if crop(frame, layout.dialog(50, 645, 133, 673))[:, :, 2].mean() < 120:
            return {"screen": "wait"}
        return None
    # Exclude the clipped "Me" label, which makes OCR read 4 as h.
    score = ocr.read(frame, layout.dialog(137, 540, 208, 573))
    match = re.fullmatch(r"(?:Me\s+)?(\d{1,2})\s*/\s*21", score)
    if match and int(match[1]) > 21:
        return {"screen": "wait"}
    if match:
        return {"screen": "dice", "points": int(match[1])}
    return None


def reward(frame, layout=STANDARD):
    label = ocr.read(frame, layout.dialog(39, 252, 282, 296))
    if label not in ("You Forgot", "You Received"):
        return None
    name = canonical(ocr.read(frame, layout.dialog(45, 293, 275, 316), 185, True))
    if not name and label == "You Received":
        name = canonical(ocr.read(frame, layout.dialog(89, 311, 288, 334), 185, True))
    field = "lost" if label == "You Forgot" else "gained"
    return {"screen": "dismiss", field: name}


def miner_dialog(frame, layout):
    if (
        miner.looks_like_board(frame, layout)
        and "miner" in ocr.read(frame, layout.dialog(70, 67, 246, 97)).lower()
    ):
        return treasure_miner(frame, layout)
    return None


def read_mine(frame, layout):
    board, picks = miner.scan(frame, layout)
    footer = ocr.read(frame, layout.dialog(42, 630, 278, 660)).lower()
    return MineReading(board, picks, footer, layout)


def treasure_miner(frame, layout=STANDARD, *, choose=choose_tile):
    return read_mine(frame, layout).plan(choose)


def gold_ribbon(frame, y):
    for x in (51, 270):
        b, g, r = frame[y * 4, x * 4]
        if b > 45 or g < 135 or r < 190:
            return False
    return True


def forgotten_ribbon(frame):
    # The shifted "You Forgot" dialog has a grey ribbon instead of a gold one.
    return all(pixels.near(frame, x, 252, (90, 90, 90)) for x in (51, 270))


def claim_visible(frame):
    # Cheap wake-up hint only. The ribbon must have a white footer.
    if not (gold_ribbon(frame, 270) or gold_ribbon(frame, 252) or forgotten_ribbon(frame)):
        return False
    footer = crop(frame, (59, 626, 262, 662))[::4, ::4]
    return (footer.min(axis=2) > 180).mean() > 0.04


def claim_reward(frame):
    if ocr.read(frame, (59, 626, 262, 662)).casefold() == "tap anywhere to claim":
        if forgotten_ribbon(frame):
            offer = reward(frame, HIGHER)
            if offer and "lost" in offer:
                return {**offer, "reason": "tap anywhere to claim"}
            return None
        offer = reward(frame)
        if not offer and gold_ribbon(frame, 252):
            offer = reward(frame, HIGHER)
        if offer and "gained" in offer:
            return {**offer, "reason": "tap anywhere to claim"}


def wise_monk(frame):
    if ocr.read(frame, (98, 59, 221, 86)) != "Wise Monk":
        return None
    if (
        pixels.near(frame, 43, 634, [215, 241, 255])
        and pixels.near(frame, 25, 635, [69, 38, 50])
        and ocr.read(frame, (26, 504, 290, 530)) == "Spend 25% HP to meditate again"
    ):
        return {"screen": "dismiss", "game": "wise_monk"}
    if (
        ocr.read(frame, (53, 502, 265, 530)) == "Meditate to learn a skill"
        and ocr.read(frame, (113, 615, 205, 653)) == "SPIN"
    ):
        return {"screen": "spin", "game": "wise_monk"}


def lucky_treasure(frame, layout=STANDARD):
    dy = layout.center
    if "LUCKY TREASURE" not in ocr.read(frame, layout.dialog(32, 204, 290, 245)):
        return None
    button = layout.dialog(91, 580, 228, 619)
    # The green button disappears completely while the reels are spinning.
    b, g, r = cv2.split(crop(frame, button))
    if ((r > 110) & (g < 80) & (b < 100)).mean() > 0.9:
        return {"screen": "wait", "reason": "lucky treasure animation"}
    if ocr.read(frame, button) == "SPIN!":
        return {"screen": "spin", "shifted": True} if dy else {"screen": "spin"}


def treasure_cards(frame):
    # Check the gold header before OCR, as most frames are unrelated battles.
    b, g, r = frame[106 * 4, 70 * 4]
    if b > 45 or g < 135 or r < 190:
        return None
    if ocr.read(frame, (75, 90, 244, 125)) != "Dig for Treasure":
        return None
    waiting = {"screen": "wait", "reason": "treasure animation"}
    counts = []
    for x0, y in ((51, 199), (62, 239), (71, 277)):
        lights = [
            crop(frame, (x - 11, y - 11, x + 11, y + 11)).mean() > 84
            for x in range(x0, x0 + 81, 40)
        ]
        if all(lights) or lights != sorted(lights, reverse=True):
            return waiting
        counts.append(sum(lights))
    opened = 0
    target = None
    for y in (363, 439, 515):
        for x in (45, 121, 197, 273):
            patch = crop(frame, (x - 30, y - 30, x + 30, y + 30))
            red = patch[:, :, 2].mean()
            if red > 115:
                opened += 1
            elif red < 28 and patch[:, :, 0].mean() > 90:
                target = target or (x, y)
            else:
                return waiting
    if not target or opened != sum(counts):
        return waiting
    return {"screen": "minigame", "x": target[0], "y": target[1], "game": "treasure"}


def chest_prompt(frame, *, shifted=False):
    if shifted:
        if (
            ocr.read(frame, HIGHER.dialog(52, 91, 266, 126)).casefold() == "you found a chest!"
            and ocr.read(frame, HIGHER.dialog(60, 575, 255, 608), 0).casefold()
            == "tap anywhere to open!"
        ):
            return {"screen": "dismiss", "reason": "open chest", "shifted": True}
        return None
    if "you found a chest" not in ocr.read(frame, (52, 91, 266, 126)).lower():
        return None
    if ocr.read(frame, (60, 575, 255, 608)).lower().rstrip("!") == "tap anywhere to open":
        return {"screen": "dismiss", "reason": "open chest"}
    return {"screen": "dismiss"}
