"""Local cues for free offers, ad rewards, VIP cards and daily quests."""

import re

import cv2

from rogue_bot.adapters.vision.entry import footer_cross, label
from rogue_bot.adapters.vision.ocr import crop, read
from rogue_bot.adapters.vision.pixels import near

GREEN = [59, 224, 192]
CREAM = [215, 241, 255]


def reward_prompt(frame):
    for title, prompt in (
        ((110, 222, 210, 252), (60, 614, 260, 641)),
        ((111, 291, 210, 319), (72, 642, 251, 666)),
    ):
        if read(frame, prompt) == "Tap anywhere to claim" and any(
            read(frame, title, t) == "Rewards" for t in (180, 0, 65)
        ):
            return True
    return False


def video_tile(frame, x, y):
    # White triangle surrounded by purple on the yellow ad button.
    center = crop(frame, (x - 2, y - 2, x + 3, y + 3))
    tile = crop(frame, (x - 7, y - 3, x + 8, y + 5))
    purple = cv2.inRange(tile, (178, 20, 90), (255, 135, 237))
    return bool((center.min(axis=2) > 206).mean() > 0.09 and (purple > 0).mean() > 0.42)


def ad_button(frame, x, y):
    return near(frame, x - 14, y, [0, 185, 243]) and video_tile(frame, x, y)


def badge(frame, x, y):
    area = crop(frame, (x - 8, y - 9, x + 9, y + 10))
    red = cv2.inRange(area, (0, 0, 180), (120, 125, 255))
    return cv2.countNonZero(red) > 580


def home_controls(frame):
    # Slots on the left move as events rotate. Match both lines before entering VIP.
    vip = next(
        (
            y
            for y in range(227, 449, 43)
            if read(frame, (8, y, 45, y + 11)) == "Cards"
            and label(frame, (7, y - 9, 49, y), 120) == "VIP"
        ),
        None,
    )
    return dict(
        vip_y=vip - 16 if vip else None,
        energy_icon=bool(
            near(frame, 126, 56, [255, 239, 60]) and near(frame, 126, 62, [255, 235, 42])
        ),
        store_icon=bool(
            near(frame, 30, 649, [142, 138, 249]) and near(frame, 23, 646, [59, 30, 127])
        ),
        quests=read(frame, (274, 222, 316, 238)) == "Quests",
        modes=read(frame, (270, 581, 316, 600)) == "Modes",
    )


def energy(frame):
    if footer_cross(frame, 523, 530) != 526 or read(frame, (82, 190, 235, 222)) != "Purchase":
        return None
    if read(frame, (36, 412, 105, 433)) != "Daily Pack":
        return None
    pack = read(frame, (200, 445, 280, 469)) == "Free" and near(frame, 214, 456, GREEN)
    count = re.fullmatch(r"Chances Left Today:\s*(\d+)", read(frame, (39, 336, 155, 359), 120))
    return dict(
        screen="energy",
        pack=bool(pack),
        ads=int(count[1]) if count else None,
        video=bool(ad_button(frame, 97, 377)),
    )


def vip(frame):
    if not near(frame, 32, 662, CREAM) or read(frame, (114, 650, 205, 674)) != "Claim All":
        return None
    if label(frame, (15, 424, 108, 452), 180) != "VIPCARD":
        return None
    if near(frame, 115, 661, GREEN):
        return dict(screen="vip", available=True)
    if near(frame, 115, 661, [170, 135, 136]):
        return dict(screen="vip", available=False)


def chest_offer(frame, left):
    if (
        near(frame, left + 15, 495, GREEN)
        and read(frame, (left + 7, 484, left + 103, 507)) == "Free"
    ):
        return "free"
    if ad_button(frame, left + 16, 495) and badge(frame, left + 31, 479):
        return "ad"


def store(frame):
    if read(frame, (9, 662, 63, 680)) != "Shop":
        return None
    if (
        read(frame, (45, 338, 139, 360)) == "Silver Chest"
        and read(frame, (171, 337, 283, 359)) == "Obsidian Chest"
    ):
        return dict(
            screen="chests", silver=chest_offer(frame, 36), obsidian=chest_offer(frame, 172)
        )
    if read(frame, (218, 589, 284, 609)) != "Top Up":
        return None
    if read(frame, (32, 476, 97, 496)) == "Coins":
        if near(frame, 38, 523, GREEN) and read(frame, (34, 512, 98, 534)) == "Free":
            return dict(screen="coins", offer="free")
        return dict(screen="coins", offer="ad" if ad_button(frame, 66, 523) else None)
    if (
        read(frame, (30, 142, 99, 164)) == "x120"
        and label(frame, (40, 201, 87, 217), 180) == "GEMS"
    ):
        if near(frame, 38, 245, GREEN) and read(frame, (34, 234, 98, 256)) == "Free":
            return dict(screen="gems", offer="free")
        return dict(screen="gems", offer="ad" if ad_button(frame, 66, 245) else None)


def chest_reward(frame):
    return read(frame, (85, 587, 231, 609), 0) == "Tap to Continue" and "equipment in" in read(
        frame, (44, 507, 275, 526), 0
    )


def quests(frame):
    if (
        footer_cross(frame, 558, 563) != 560
        or read(frame, (82, 119, 240, 150)) != "Daily Quests"
    ):
        return None
    if read(frame, (92, 491, 136, 519)) != "Daily":
        return None
    # The game sorts completed tasks to the top after each claim.
    button = read(frame, (236, 257, 271, 279)).upper()
    if button == "CLAIM" and near(frame, 236, 269, GREEN):
        title = read(frame, (71, 251, 222, 279), 120)
        return dict(screen="quests", title=title) if title else None
    if button not in {"GO", "CLAIMED"}:
        return None
    points = read(frame, (34, 212, 74, 231))
    if not points.isdecimal():
        return None
    for i, score in enumerate((20, 40, 60, 80, 100)):
        if int(points) < score:
            break
        # The lid opens after all earned milestones are paid together.
        x = 103 + 39 * i
        if near(frame, x, 197, [178, 192, 24]) and near(frame, x, 200, [33, 188, 247]):
            return dict(screen="quests", milestone=score)
    return dict(screen="quests", milestone=None)


def quest_reward(frame):
    if (
        read(frame, (84, 623, 232, 653)) == "Tap to Continue"
        and read(frame, (90, 526, 230, 555)) == "Skip Animation"
    ):
        return {"screen": "quest_pack"}
    if read(frame, (89, 661, 228, 689), 0) == "Tap to continue":
        return {"screen": "quest_cards"}
