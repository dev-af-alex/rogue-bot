"""Board movement, speed, combat progress, revives and results."""

import re

import cv2
import numpy as np

from rogue_bot.adapters.vision import minigames, ocr, pixels
from rogue_bot.adapters.vision.ocr import crop, white_text
from rogue_bot.domain.layout import HIGHER, STANDARD


def dice_state(frame):
    # Both dice buttons have solid-colored top faces with light pips.
    area = crop(frame, (127, 574, 184, 617))
    b, g, r = cv2.split(area)
    if ((r > 224) & (b > 150) & (g > 183)).mean() < 0.12:
        return None
    if ((r > 200) & (g < 110) & (b < 90)).mean() > 0.42:
        return "roll"
    if ((r > 125) & (g > 155) & (b < 50)).mean() > 0.42:
        return "wait"
    return None


def speed_visible(frame):
    # The speed control stays bright on the moving board and in combat.
    # It disappears on paths and dims behind dialogs. Never mask a red die.
    badge = cv2.resize(crop(frame, (15, 646, 68, 672)), (53, 26), interpolation=cv2.INTER_AREA)
    b, g, r = cv2.split(badge)
    chevrons = (b > 132) & (b < 190) & (g > 195) & (r > 205)
    background = (r < 78) & (r > 42) & (g < 61) & (g > 30) & (b > 54) & (b < 97)
    return chevrons.mean() > 0.08 and background.mean() > 0.25


def game_speed(frame):
    if speed_visible(frame):
        label = ocr.read(frame, (42, 648, 66, 667), 150).casefold()
        if re.fullmatch(r"[x×][1-4]", label):
            return int(label[1])
    return None


def speed_control(frame):
    value = game_speed(frame)
    if value and value < 4:
        return {"screen": "speed", "multiplier": value}
    return None


def automatic_play(frame, *, probe=False):
    if not speed_visible(frame):
        return False
    b, g, r = cv2.split(crop(frame, (127, 574, 184, 617)))
    red = (r > 190) & (g < 120) & (b < 100)
    if red.mean() <= 0.24:
        return True
    # Combat damage can briefly resemble the die in a full-resolution frame.
    if red.mean() >= 0.42 or dice_state(frame) == "roll":
        return False
    # A red skill icon can cover the upper half of the die region.
    # During combat the strip below the icon is dark, unlike the die base.
    if crop(frame, (130, 610, 181, 634))[:, :, 2].mean() < 45:
        return True
    if probe:
        return False  # Resolve an ambiguous die on the next verified frame.
    b, g, r = cv2.split(crop(pixels.resample(frame), (127, 574, 184, 617)))
    if ((r > 190) & (g < 120) & (b < 100)).mean() <= 0.24:
        return True
    # A red skill can also cover the strip below the die. Confirm the full
    # round counter only on a full scan, never on a video probe.
    return dice_state(frame) is None and round_counter(frame, HIGHER) is not None


def combat_watch(frame):
    """Only wake the full detector. Video probes never authorize input."""
    if not automatic_play(frame, probe=True):
        return None

    def speed_mask(image):
        return white_text(crop(image, (42, 648, 66, 667)), 150)

    initial = speed_mask(frame)

    def interrupted(image):
        return (
            revive_visible(image)
            or minigames.claim_visible(image)
            or not np.array_equal(speed_mask(image), initial)
            or not automatic_play(image, probe=True)
        )

    return interrupted


def victory_crown(frame):
    # The gold centre moves upwards before the result banner unfolds.
    crown = crop(frame, (120, 40, 198, 160))[::4, ::4].astype(int)
    return (np.max(abs(crown - [125, 242, 255]), axis=2) < 12).mean() > 0.09


def continue_point(frame, layout=STANDARD):
    # The optional x2 offer expires, moving the free button to the centre.
    dy = layout.center

    def locate(image):
        if ocr.read(image, layout.dialog(26, 592, 154, 649)) == "Continue":
            return (92, 616 - dy)
        if ocr.read(image, layout.dialog(99, 583, 219, 622)) == "Continue":
            return (159, 602 - dy)
        return None

    point = locate(frame)
    if not point and frame is not None and victory_crown(frame):
        return locate(pixels.resample(frame))
    return point


def battle_result(frame, layout=STANDARD):
    dy = layout.center
    rolls = ocr.read(frame, layout.dialog(80, 245, 239, 288))

    def title(offset):
        text = ocr.read(frame, (74, 158 - offset, 245, 199 - offset), 0).upper()
        return re.sub("[^A-Z]", "", text)

    banner = title(dy)
    # The outlined C is sometimes read as a G on a half-scale screenshot.
    victory = banner.replace("G", "C") == "VICTORY"
    if dy and not victory and rolls == "30 Rolls" and victory_crown(frame):
        victory = title(dy - 4).replace("G", "C") == "VICTORY"
    if not re.fullmatch(r"\d+ Rolls?", rolls) or not continue_point(frame, layout):
        return {"screen": "retry", "reason": "victory animation"} if victory else None
    if (
        banner == "DEFEAT"
        and ocr.read(frame, layout.dialog(96, 228, 223, 250)) == "You Survived"
    ):
        return {"screen": "defeat", "shifted": True} if dy else {"screen": "defeat"}
    if rolls == "30 Rolls" and victory:
        return {"screen": "victory", "shifted": True} if dy else {"screen": "victory"}
    return None


def waiting_banner(text):
    return bool(re.search(r"round\s*\d+|boss in.*rolls|wave \d+/\d+", text, re.I))


def round_counter(frame, layout):
    banner = ocr.read(frame, layout.header(76, 73, 242, 93))
    match = re.fullmatch(r"Round\s+([1-9]|[12]\d|30)/30(?:\s+Wave\s+([1-3])/3)?", banner, re.I)
    if match:
        return int(match[1]), int(match[2]) if match[2] else None
    return None


def combat_position(frame):
    if not automatic_play(frame):
        return None
    return round_counter(frame, STANDARD) or round_counter(frame, HIGHER)


def video_revive_button(frame):
    # Two-button layout: crystals on the left, orange Free button on the right.
    b, g, r = cv2.split(crop(frame, (201, 396, 263, 426)))
    if ((b < 80) & (g > 140) & (r > 210)).mean() < 0.5:
        return False
    b, g, r = cv2.split(crop(frame, (179, 399, 201, 421)))
    purple = (b > 130) & (g < 145) & (r > 90) & (r < 220)
    if purple.mean() < 0.45:
        return False
    return ocr.read(frame, (209, 394, 262, 427)) == "Free"


def revive_visible(frame):
    b, g, r = frame[226 * 4, 45 * 4]
    return b > 100 and g < 95 and r < 120


def revive_offer(frame):
    # The countdown changes every second. Recheck the offer, not the timer.
    if not revive_visible(frame):
        return None
    if ocr.read(frame, (88, 221, 233, 251)) != "Revive Now!":
        return None
    # Keep paid, unavailable and unreadable variants out of the model fallback.
    unavailable = {"screen": "wait", "reason": "unconfirmed free revive"}
    if video_revive_button(frame):
        return {"screen": "revive", "video_free": True}
    b, g, r = frame[393 * 4, 119 * 4]
    if not (b < 90 and g > 185 and r > 150):
        return unavailable
    balance = ocr.read(frame, (67, 362, 250, 384), 0)
    match = re.fullmatch(r"Free Revives left today: ([1-9]\d*)/([1-9]\d*)", balance)
    if not match or int(match[1]) > int(match[2]):
        return unavailable
    if ocr.read(frame, (144, 392, 206, 433)) != "Revive":
        return unavailable
    return {"screen": "revive", "free_left": int(match[1])}


def moving_on_board(frame):
    # Pale die above the board and a roll counter also occur at forks.
    # Sample the rim so a two-digit roll cannot cover the right probe.
    if not all(
        np.max(abs(frame[4 * y, 4 * x].astype(int) - [255, 239, 240])) < 12
        for x, y in ((140, 150), (152, 184), (173, 150))
    ):
        return False
    return (
        dice_state(frame) != "roll"
        and (
            re.fullmatch(r"\d{1,2}/30", ocr.read(frame, (0, 380, 46, 398)))
            or re.fullmatch(r"\d{1,2}/30", ocr.read(frame, (0, 378, 46, 403), 230))
            or re.fullmatch(
                r"\d{1,2}/30", ocr.read(pixels.resample(frame), (0, 378, 46, 403), 230)
            )
        )
        and ocr.read(frame, (57, 606, 142, 631)) != "Path A"
        and ocr.read(frame, (176, 606, 262, 631)) != "Path B"
    )
