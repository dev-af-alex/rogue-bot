import unittest

from rogue_bot.application.miner import choose_tile
from rogue_bot.domain.miner import Board, placements
from rogue_bot.domain.series import Series


class MinerTest(unittest.TestCase):
    def test_higher_board_shares_tile_centers_with_taps_and_rechecks_footer(self):
        from unittest.mock import patch

        import numpy as np

        from rogue_bot.adapters.vision import miner, ocr, screens, verification
        from rogue_bot.application.session import plan
        from rogue_bot.domain.layout import HIGHER
        from rogue_bot.domain.miner import center

        frame = np.full((2772, 1272, 3), 40, np.uint8)
        ocr.crop(frame, (20, 279, 298, 557))[:] = (80, 120, 190)
        ocr.crop(frame, (20, 247, 299, 267))[:] = 160
        labels = {
            (70, 49, 246, 79): "Treasure Miner",
            (42, 612, 278, 642): "Tap tiles to dig up hidden treasures",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame, layout=HIGHER)
            self.assertIsNotNone(view)
            self.assertEqual(view["picks"], 9)
            series = Series(1, phase="playing")
            x, y = center(view["cell"])
            self.assertEqual(plan(view, series, set(), frame), ("dig", (x, y - 18)))
            self.assertFalse(verification.stale(frame, view, (x, y - 18), series, None))
            del labels[42, 612, 278, 642]
            self.assertTrue(verification.stale(frame, view, (x, y - 18), series, None))
            ocr.crop(frame, (x - 18, y - 36, x + 18, y))[:] = 20
            board, _ = miner.scan(frame, HIGHER)
            self.assertEqual(board.revealed[tuple(view["cell"])], "empty")

    def test_depleted_board_keeps_its_border(self):
        import numpy as np

        from rogue_bot.adapters.vision.miner import looks_like_board

        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        frame[250 * 4 : 605 * 4, 18 * 4 : 300 * 4] = (55, 64, 91)
        frame[295 * 4 : 575 * 4] = 0
        self.assertTrue(looks_like_board(frame))
        frame[585 * 4 :] = 0
        self.assertFalse(looks_like_board(frame))

    def test_return_to_partly_dug_board(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.minigames import treasure_miner

        board = Board({(x, 0): "empty" for x in range(7)})
        board.revealed.update({(0, 1): "empty", (1, 1): "empty"})
        with patch(
            "rogue_bot.adapters.vision.ocr.read",
            return_value="Tap tiles to dig up hidden treasures",
        ):
            with patch("rogue_bot.adapters.vision.miner.scan", return_value=(board, 9)):
                self.assertNotIn(tuple(treasure_miner(None)["cell"]), board.revealed)
            with patch("rogue_bot.adapters.vision.miner.scan", return_value=(board, 8)):
                self.assertNotIn("cell", treasure_miner(None))

    def test_expired_board_never_asks_the_planner_for_a_tile(self):
        from unittest.mock import Mock, patch

        from rogue_bot.adapters.vision.minigames import treasure_miner

        choose = Mock(return_value=(2, 1))
        board = Board({})
        with (
            patch("rogue_bot.adapters.vision.ocr.read", return_value="Tap tiles"),
            patch("rogue_bot.adapters.vision.miner.scan", side_effect=[(board, 8), (board, 9)]),
        ):
            self.assertNotIn("cell", treasure_miner(None, choose=choose))
            choose.assert_not_called()
            self.assertEqual(treasure_miner(None, choose=choose)["cell"], [2, 1])
            choose.assert_called_once_with(board, 9)

    def test_sizes_and_orientations(self):
        for color, count, size in [
            ("red", 49, 1),
            ("yellow", 35, 3),
            ("purple", 28, 4),
            ("blue", 36, 4),
            ("green", 30, 6),
        ]:
            shapes = placements(color)
            self.assertEqual(len(shapes), count)
            self.assertTrue(all(len(shape) == size for shape in shapes))

    def test_finish_yellow_before_blue(self):
        board = Board(
            {
                (0, 0): "yellow",
                (1, 0): "yellow",
                (3, 3): "blue",
                (3, 4): "blue",
                (4, 3): "blue",
            }
        )
        self.assertEqual(choose_tile(board, 1), (2, 0))

    def test_finish_purple_vertically(self):
        board = Board({(2, 0): "purple", (2, 1): "purple", (2, 3): "purple"})
        self.assertEqual(choose_tile(board, 1), (2, 2))

    def test_no_green_or_open_cells(self):
        board = Board({(0, 0): "green", (4, 3): "empty"})
        self.assertNotIn(
            choose_tile(board, 9),
            {(4, 3)} | {(x, y) for x in range(3) for y in range(2)},
        )
        self.assertIsNone(choose_tile(board, 0))

    def test_one_pick_cannot_finish_blue_from_one_part(self):
        board = Board({(0, 0): "blue"})
        self.assertNotIn(choose_tile(board, 1), {(0, 0), (0, 1), (1, 0), (1, 1)})

    def test_edges_identify_open_end(self):
        board = Board({(2, 0): "yellow"}, {(2, 0): frozenset({(-1, 0)})})
        self.assertIn(choose_tile(board, 2), [(0, 0), (1, 0)])

    def test_partial_green_is_avoided_even_with_ambiguous_edges(self):
        board = Board({(3, 3): "green"})
        possible = set().union(*(s for s in placements("green") if (3, 3) in s))
        self.assertNotIn(choose_tile(board, 8), possible)

    def test_last_pick_after_finding_red(self):
        board = Board({(0, 0): "red", (6, 6): "green"})
        self.assertNotIn(
            choose_tile(board, 1),
            [None, (0, 0), (6, 6), (4, 5), (5, 5), (6, 5), (4, 6), (5, 6)],
        )

    def test_inconsistent_board(self):
        self.assertIsNone(choose_tile(Board({(1, 1): "yellow", (1, 2): "yellow"}), 7))

    def test_each_tile_color(self):
        import numpy as np

        from rogue_bot.adapters.vision.miner import tile

        for color, bgr in {
            "red": (40, 40, 245),
            "green": (30, 215, 30),
            "blue": (240, 170, 0),
            "purple": (250, 20, 180),
            "yellow": (0, 175, 250),
            "empty": (8, 15, 28),
            "covered": (90, 135, 182),
        }.items():
            self.assertEqual(tile(np.full((36, 36, 3), bgr, np.uint8)), color)

    def test_board_controls(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.minigames import treasure_miner
        from rogue_bot.application.session import plan

        board = Board({(2, 0): "yellow"}, {(2, 0): frozenset({(-1, 0)})})
        for picks, button, action in [
            (8, "Tap tiles to dig up hidden treasures", "dig"),
            (7, "Tap tiles to dig up hidden treasures", None),
            (8, "Leave", None),
            (0, "Leave", "leave"),
            (0, "Watch ad", None),
        ]:
            with (
                patch("rogue_bot.adapters.vision.miner.scan", return_value=(board, picks)),
                patch("rogue_bot.adapters.vision.ocr.read", return_value=button),
            ):
                view = treasure_miner(None)
            actual, point = plan(view, Series(1, phase="playing"), set(), None)
            self.assertEqual(actual, action)
            if actual == "dig":
                self.assertIn(point, [(40, 316), (79, 316)])
            self.assertEqual(
                plan(view, Series(1, phase="returning"), set(), None), (None, None)
            )

    def test_block_counts_match_enumeration(self):
        from unittest.mock import patch

        import numpy as np

        from rogue_bot.application import miner
        from rogue_bot.domain.miner import GRID, candidates

        colors = ("green", "purple", "blue", "yellow")
        for board in (
            Board({}),
            Board({(1, 1): "purple", (2, 2): "empty"}),
            Board({(1, 1): "green", (5, 5): "blue"}, {(1, 1): frozenset({(1, 0)})}),
        ):
            options = {c: candidates(board, c) for c in colors}
            # Match the original summation order for the red tile residual.
            order = sorted(colors, key=lambda c: len(options[c]))
            # Independently enumerate the full Cartesian product. Filter each
            # pair of colors by disjoint sets instead of using the bot's bit masks.
            valid = np.ones(tuple(len(options[c]) for c in order), dtype=bool)
            for i, c in enumerate(order):
                for j, other in enumerate(order[:i]):
                    pairs = np.array(
                        [[a.isdisjoint(b) for b in options[c]] for a in options[other]]
                    )
                    shape = [1] * 4
                    shape[j], shape[i] = pairs.shape
                    valid &= pairs.reshape(shape)
            total = valid.sum()
            counts = {c: np.zeros(49) for c in colors}
            for i, c in enumerate(order):
                weights = valid.sum(axis=tuple(j for j in range(4) if j != i))
                for shape, weight in zip(options[c], weights, strict=True):
                    for x, y in shape:
                        counts[c][y * 7 + x] += weight
            expected = {c: counts[c] / total for c in order}
            free = np.maximum(0, 1 - sum(expected.values()))
            for cell in board.revealed:
                free[GRID.index(cell)] = 0
            expected["red"] = free / free.sum()
            actual = miner.probabilities(board)
            for c, values in expected.items():
                np.testing.assert_array_equal(actual[c], values)
            for picks in (1, 5, 9):
                with patch.object(miner, "probabilities", return_value=expected):
                    best = choose_tile(board, picks)
                self.assertEqual(choose_tile(board, picks), best)
        self.assertEqual(miner.probabilities(Board({(0, 0): "red", (1, 1): "red"})), {})

    def test_random_boards_never_repeat_greens_or_opened_tiles(self):
        from random import Random

        from rogue_bot.domain.miner import GRID

        rng = Random(485)
        for _ in range(20):
            visible = Board({})
            hidden = {}
            for color in ("green", "purple", "blue", "yellow", "red"):
                choices = [s for s in placements(color) if s.isdisjoint(hidden)]
                shape = rng.choice(choices)
                hidden.update(dict.fromkeys(shape, color))
            for picks in range(9, 0, -1):
                cell = choose_tile(visible, picks)
                self.assertIn(cell, GRID)
                self.assertNotIn(cell, visible.revealed)
                if hidden.get(cell) == "green":
                    self.assertNotIn("green", visible.revealed.values())
                visible.revealed[cell] = hidden.get(cell, "empty")
