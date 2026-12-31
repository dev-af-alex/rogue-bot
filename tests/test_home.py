import unittest
from unittest.mock import patch

from rogue_bot.adapters.vision import fishing
from rogue_bot.domain.home import Card, PanelPage, ScrollableList


def page(panel, *labels, **ends):
    return PanelPage(panel, tuple(Card(name, i) for i, name in enumerate(labels)), **ends)


class NavigatorTest(unittest.TestCase):
    def test_unknown_dialog_and_invalid_close_coordinates_never_authorize_input(self):
        from rogue_bot.domain.navigation import Navigator, OverlayHandler
        from rogue_bot.domain.series import Series

        nav = Navigator(Series(1))
        for view in ({"screen": "unknown"}, {"screen": "notice", "footer_y": 200}):
            self.assertEqual(nav.next_step(view), (None, None))
            self.assertEqual(OverlayHandler.close_notice(view), (None, None))
        self.assertEqual(nav.next_step({"screen": "notice"}), ("close_notice", (159, 665)))


class PanelTest(unittest.TestCase):
    def test_short_pages_require_an_unbroken_overlap(self):
        from itertools import product

        pages = [labels for n in range(1, 4) for labels in product(("a", "b", ""), repeat=n)]
        for a, b in product(pages, repeat=2):
            search = ScrollableList("events", "target")
            first = search.advance(page("events", *a, top=True))[0]
            if "" in a:
                self.assertEqual(first, "unknown")
                continue
            self.assertEqual(first, "later")
            second = search.advance(page("events", *b, bottom=True))[0]
            overlap = any(a[i:] == b[: len(a) - i] for i in range(len(a)))
            expected = "absent" if overlap and a != b and "" not in b else "unknown"
            self.assertEqual(second, expected, (a, b))

    def test_find_reordered_and_skip_unknown(self):
        for panel in ("events", "offers"):
            for labels in [("?", "fish"), ("fish", "other")]:
                search = ScrollableList(panel, "fish")
                result, card = search.advance(page(panel, *labels))
                self.assertEqual((result, card.y), ("found", labels.index("fish")))

    def test_absence_requires_both_ends_and_overlap(self):
        for panel in ("events", "offers"):
            search = ScrollableList(panel, "target")
            self.assertEqual(search.advance(page(panel, "b", "c"))[0], "earlier")
            self.assertEqual(search.advance(page(panel, "a", "b", top=True))[0], "later")
            self.assertEqual(search.advance(page(panel, "b", "c", bottom=True))[0], "absent")
            search = ScrollableList(panel, "target")
            search.advance(page(panel, "a", top=True))
            self.assertEqual(search.advance(page(panel, "b", bottom=True))[0], "unknown")

    def test_stalled_ambiguous_cancelled_and_wrong_panel(self):
        search = ScrollableList("events", "fish")
        first = page("events", "quests", "hero", top=True)
        search.advance(first)
        self.assertEqual(search.advance(first)[0], "unknown")
        self.assertEqual(search.advance(page("offers", "fish"))[0], "stop")
        self.assertEqual(search.advance(page("events", "fish"), cancelled=True)[0], "stop")
        self.assertEqual(search.advance(page("events", "fish", "fish"))[0], "unknown")
        self.assertEqual(
            ScrollableList("offers", "x", 0).advance(page("offers", "a"))[0], "unknown"
        )

    def test_unknown_cards_do_not_prove_target_absent(self):
        search = ScrollableList("events", "fish")
        first = page("events", "quests", "hero", top=True)
        self.assertEqual(search.advance(first)[0], "later")
        self.assertEqual(search.advance(page("events", "hero", "", bottom=True))[0], "unknown")

    def test_higher_home_finds_the_fishing_icon_at_its_actual_position(self):
        labels = {(271, 355, 317, 378): "Fishing\nJourney"}
        with (
            patch.object(
                fishing, "entry_screen", return_value={"screen": "home", "shifted": True}
            ),
            patch.object(fishing, "read", side_effect=lambda f, r, **kw: labels.get(r, "")),
        ):
            self.assertEqual(fishing.event_icon(None), {"screen": "fishing_icon", "y": 350})
            labels[271, 311, 317, 334] = "Fishing\nJourney"
            self.assertIsNone(fishing.event_icon(None))

    def test_fishing_requires_one_complete_visible_label(self):
        with patch.object(fishing, "entry_screen", return_value={"screen": "home"}):
            for labels, expected in [
                (["", "Fishing Journey", "", "", "", ""], {"screen": "fishing_icon", "y": 341}),
                (["Fishing"] * 6, None),
                (["Fishing Journey"] * 6, None),
            ]:
                with patch.object(fishing, "read", side_effect=labels):
                    self.assertEqual(fishing.event_icon(None), expected)
