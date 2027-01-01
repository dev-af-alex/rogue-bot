"""Skill cards and one- or two-step Power Up dialogs."""

from rogue_bot.adapters.catalog import canonical
from rogue_bot.adapters.vision import ocr, pixels
from rogue_bot.adapters.vision.ocr import crop
from rogue_bot.domain.layout import STANDARD

SKILL_ROWS = STANDARD.skill_rows()


def skill_names(frame, rows=SKILL_ROWS):
    return [canonical(ocr.read(frame, (89, y, 285, y + 20), 185, green=True)) for y in rows]


def recover_power_up(names, owned, frame, rows=SKILL_ROWS):
    # A lingering glow can erase the dark outline of a learned skill.
    if names.count(None) != 1:
        return None
    index = names.index(None)
    y = rows[index]
    name = canonical(ocr.read(frame, (89, y, 285, y + 20), 230, green=True))
    if not name or name not in owned:
        return None
    recovered = names.copy()
    recovered[index] = name
    return {"screen": "skills", "skills": recovered, "reroll": False}


def visible_slots(frame, rows):
    """Count consecutive bright cards only when all unused slots are dark."""
    brightness = [crop(frame, (100, y + 37, 260, y + 63)).mean() for y in rows]
    visible = [135 < value < 240 for value in brightness]
    count = sum(visible)
    if all(visible[:count]) and all(value < 90 for value in brightness[count:]):
        return count
    return 0


def trash_label(frame, y):
    # The right border sometimes looks like punctuation. Confirm with a tighter crop.
    title = ocr.read(frame, (89, y, 285, y + 20), 185, green=True)
    if title.strip(" )") == "Trash":
        return True
    return (
        title.strip(" )|;") == "Trash"
        and ocr.read(frame, (89, y, 200, y + 20), 185, green=True) == "Trash"
    )


def skill_offer(frame, header, retry_owned=None, *, layout=STANDARD, raised=False):
    rows = layout.skill_rows(raised=raised)
    names = skill_names(frame, rows)
    if not raised and not all(names):
        names = skill_names(pixels.resample(frame), rows)
    waiting = {"screen": "settling"}
    if all(names):
        if raised:
            return layout.mark(dict(waiting, cards=names))
        reroll = ocr.read(frame, layout.reroll_box)
        return layout.mark(
            {
                "screen": "skills",
                "skills": names,
                "reroll": reroll.lower().replace(" ", "") == "reroll(1)",
            }
        )

    # Missing text alone never proves a slot empty. The four-slot upgrade
    # dialog only has a confirmed partial layout with three cards.
    count = visible_slots(frame, rows)
    if not count or (raised and count != 3) or any(names[count:]):
        return waiting
    if count == len(rows):
        if "POWER" in header and retry_owned:
            recovered = recover_power_up(names, retry_owned, frame, rows)
            if recovered:
                return layout.mark(recovered)
        return waiting
    if count == 1 and not names[0] and trash_label(frame, rows[0]):
        names = ["Trash"]
    if all(names[:count]):
        return layout.mark(dict(waiting, cards=names[:count]))
    return waiting


def power_next(frame, layout=STANDARD):
    return (
        ocr.read(frame, layout.dialog(110, 580, 207, 623), 185) == "NEXT"
        and ocr.read(frame, layout.dialog(97, 288, 222, 327), 185) == "POWER UP!"
    )


def centered_offer(frame, dy):
    if (
        all(pixels.near(frame, x, 255 + dy, [0, 168, 217]) for x in (51, 266))
        and ocr.read(frame, (92, 242 + dy, 225, 270 + dy)).upper() in ("POWER UP!", "LEVEL UP!")
        and ocr.read(frame, (83, 278 + dy, 233, 299 + dy)) == "Select a Skill to learn!"
    ):
        rows = (309 + dy, 392 + dy, 475 + dy)
        names = skill_names(frame, rows if dy else rows[:2])
        count = visible_slots(frame, rows)
        # Both single-card layouts include the same safe tap at (156, 348).
        if count == 1 and not any(names[1:]) and trash_label(frame, rows[0]):
            return dict(screen="settling", cards=["Trash"], centered_cards=True)
        if all(names) and count == len(names):
            reroll = (
                ocr.read(frame, STANDARD.reroll_box).lower().replace(" ", "") == "reroll(1)"
            )
            return dict(screen="skills", skills=names, reroll=reroll, centered_cards=True)
        return {"screen": "settling"}
    return None


def skill_dialog(frame, retry_owned, layout, *, quick=False):
    for dy in (0, 24):
        if offer := centered_offer(frame, dy):
            return offer
    if offer := two_step_power(frame):
        return offer
    # Both the fast color probe and the OCR fallback must inspect the same rows.
    partial = None
    for candidate in layout.candidates():
        dy = candidate.skills
        if quick and not all(pixels.near(frame, x, 213 - dy, [0, 168, 217]) for x in (51, 266)):
            continue
        header = ocr.read(frame, (70, 197 - dy, 245, 232 - dy)).upper()
        if header in ("LEVEL UP!", "POWER UP!"):
            return skill_offer(frame, header, retry_owned, layout=candidate)
        if not quick and not dy and ("LEVEL" in header or "POWER" in header):
            partial = header
    if partial:
        return skill_offer(frame, partial, retry_owned)
    return None


def two_step_power(frame):
    # Higher single offers share the banner and both captions. Only the step
    # indicators distinguish them before reading the different card rows.
    if (
        all(pixels.near(frame, x, 199, [0, 168, 217]) for x in (51, 266))
        and ocr.read(frame, (92, 188, 225, 214)).upper() == "POWER UP!"
        and ocr.read(frame, (83, 224, 233, 245)) == "Select a Skill to learn!"
    ):
        active = [pixels.near(frame, x, 258, [74, 112, 215]) for x in (140, 165)]
        if not any(active) and not any(
            pixels.near(frame, x, 258, [170, 134, 135]) for x in (140, 165)
        ):
            return None
        if active.count(True) != 1:
            return {"screen": "settling"}
        rows = (282, 365, 448)
        names = skill_names(frame, rows)
        if not all(names):
            names = skill_names(pixels.resample(frame), rows)
        if not all(names):
            return {"screen": "settling"}
        return dict(
            screen="skills", skills=names, reroll=False, power_step=active.index(True) + 1
        )
    return None
