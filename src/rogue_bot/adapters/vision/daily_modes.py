"""Local controls for the Modes list, ticket sweeps and Dungeon Dive."""

import re

from rogue_bot.adapters.vision import combat, screens, skill_cards
from rogue_bot.adapters.vision.daily_rewards import CREAM, video_tile
from rogue_bot.adapters.vision.entry import footer_cross
from rogue_bot.adapters.vision.ocr import read
from rogue_bot.adapters.vision.pixels import near, resample
from rogue_bot.domain.daily_modes import DailyModes

YELLOW = [0, 193, 249]
DIVE_TICKET = [24, 22, 110]


def detect(frame, task: DailyModes):
    if not task.opened:
        return mode_list(frame)
    if task.target != "dive":
        return sweep(frame)
    if task.dive.playing:
        return dungeon(frame)
    return lobby(frame)


def mode_list(frame):
    if not near(frame, 32, 662, CREAM):
        return None
    for shift in (0, 200):
        if (
            read(frame, (197, 511 - shift, 306, 549 - shift)) == "Crystal Mines"
            and read(frame, (189, 405 - shift, 305, 441 - shift)) == "Dungeon Dive"
        ):
            if shift and read(frame, (196, 424, 305, 451)) != "Pet Kingdom":
                return None
            return dict(screen="modes", bottom=bool(shift))


def sweep(frame):
    if footer_cross(frame, 570, 600) != 584:
        return None
    title = read(frame, (80, 130, 238, 163))
    mode = {"Crystal Mines": "mine", "Pet Kingdom": "pet"}.get(title)
    count = re.fullmatch(r"(\d+)/3", read(frame, (154, 471, 195, 495)))
    if not mode or not count:
        return None
    tickets = int(count[1])
    if near(frame, 52, 518, YELLOW) and read(
        frame, (44, 500, 152, 535), 180, multiline=True
    ).split() == ["Sweep", "previous", "stage"]:
        return dict(screen="sweep", mode=mode, tickets=tickets)
    if tickets or read(frame, (110, 501, 209, 516)) != "Dungeon Tickets x1":
        return None
    ads = re.fullmatch(r"\(([12])/2\)", read(frame, (127, 516, 193, 531)))
    if ads:
        video = near(frame, 115, 517, [0, 185, 243]) and video_tile(frame, 143, 525)
        return dict(
            screen="ticket_offer", mode=mode, tickets=0, ads=int(ads[1]), video=bool(video)
        )


def lobby(frame):
    if not near(frame, 32, 662, CREAM) or not near(frame, 129, 57, DIVE_TICKET):
        return None
    count = re.fullmatch(r"(\d+)/2", read(frame, (138, 49, 187, 69)))
    if not count or read(frame, (59, 155, 255, 180)) != "Rewards":
        return None
    if not re.fullmatch(r"Dungeon Dive|Forgotten Ruins \d+", read(frame, (72, 91, 251, 119))):
        return None
    ticket = (
        near(frame, 152, 671, DIVE_TICKET)
        and all(near(frame, x, 661, YELLOW) for x in (111, 208))
        and read(frame, (110, 645, 208, 662)) == "Challenge"
        and read(frame, (162, 661, 182, 678), 120) == "1"
    )
    return dict(screen="dive", tickets=int(count[1]), cost=1 if ticket else None)


def power_up(frame):
    if not (
        all(near(frame, x, 199, [0, 168, 217]) for x in (51, 266))
        and read(frame, (70, 184, 245, 219)) == "POWER UP!"
        and read(frame, (80, 222, 238, 245)) == "Select a Skill to learn!"
    ):
        return None
    rows = (280, 363, 446)
    names = skill_cards.skill_names(frame, rows)
    if not all(names):
        names = skill_cards.skill_names(resample(frame), rows)
    if all(names):
        return dict(screen="dive_skills", skills=names)
    return dict(screen="wait", reason="transition")


def dungeon(frame):
    if screens.level_modifiers(frame):
        return {"screen": "dive_modifiers"}
    if cards := power_up(frame):
        return cards
    if combat.dice_state(frame) == "roll":
        depth = re.fullmatch(r"Depth:\s*([123])\s*/\s*3", read(frame, (5, 127, 95, 156), 0))
        if depth:
            return dict(screen="dive_board", depth=int(depth[1]))
    if (
        near(frame, 111, 596, [97, 58, 60])
        and near(frame, 207, 596, [97, 58, 60])
        and read(frame, (110, 573, 206, 618)) == "OK"
        and re.fullmatch(r"Forgotten Ruins \d+", read(frame, (69, 310, 254, 339)))
    ):
        return {"screen": "dive_result"}
    # Level Modifiers remains visible on both the moving board and combat.
    if read(frame, (258, 590, 318, 636)) == "Modifiers":
        return {"screen": "wait", "reason": "dive_auto"}
    if screens.loading_visible(frame):
        return {"screen": "wait", "reason": "loading"}
    return None
