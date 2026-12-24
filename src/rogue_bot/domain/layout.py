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


STANDARD = Layout()
HIGHER = Layout(top=35, center=18, shop=16, skills=14)


def layout_of(view):
    return HIGHER if view.get("shifted") else STANDARD
