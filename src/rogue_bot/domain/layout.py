"""Measured vertical offsets in the game's 318 x 693 coordinate system."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Layout:
    top: int = 0
    center: int = 0
    shop: int = 0
    skills: int = 0

    def candidates(self):
        return (self, STANDARD if self == HIGHER else HIGHER)

    def dialog(self, x, y, right, bottom):
        return x, y - self.center, right, bottom - self.center

    def header(self, x, y, right, bottom):
        return x, y - self.top, right, bottom - self.top

    @property
    def token_box(self):
        return self.header(24, 71, 69, 92)

    @property
    def shop_rows(self):
        return tuple(y - self.shop for y in (307, 397, 487))

    def shop_point(self, index):
        # Preserve the measured tap centres within the three price buttons.
        return 270, self.shop_rows[index] + 48 - index

    @property
    def reroll_box(self):
        return 113, 588 - self.skills, 206, 614 - self.skills

    def skill_rows(self, *, raised=False):
        first = (241 if raised else 266) - self.skills
        return tuple(first + 83 * index for index in range(4 if raised else 3))

    def skill_point(self, index, *, raised=False):
        return 156, self.skill_rows(raised=raised)[index] + 39

    def mark(self, view):
        # Older journals omit the layout for the original coordinates.
        return dict(view, shifted=True) if self == HIGHER else view


STANDARD = Layout()
HIGHER = Layout(top=35, center=18, shop=16, skills=14)


@dataclass(frozen=True)
class RecognitionProfile:
    layout: Layout = STANDARD
    shop_label_threshold: int = 170
    shop_button_bgr: tuple[int, int, int] = (50, 145, 205)


def layout_of(view):
    return HIGHER if view.get("shifted") else STANDARD
