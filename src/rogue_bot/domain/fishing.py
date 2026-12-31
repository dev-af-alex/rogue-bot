"""One attempt spends one bait, even when the fish escapes."""

from collections import deque
from dataclasses import dataclass, field
from enum import Enum, auto
from statistics import median

from rogue_bot.domain.layout import layout_of

REEL = (159, 572)
EXCHANGE_SCREENS = {"lake", "fishing_event", "exchange_shop", "exchange_bait", "bait_reward"}
RESULTS = {"caught", "escaped"}
FALL_PER_SECOND = 50
# Initial growth in percentage points/s during holds on Peaceful Lake.
# The 50% stop measured ~37 points/s on red with Great Rod.
RISE = {
    "Rare": {"green": 6, "yellow": 12, "red": 40},
    "Epic": {"green": 5.7, "yellow": 10.7, "red": 33},
    "Legendary": {"green": 8, "yellow": 11, "red": 40},
    None: {"green": 14, "yellow": 22, "red": 65},
}


SWEEP_SPEED = 330
MAX_CAST_LATENCY = 0.2


@dataclass(frozen=True)
class NeedleStop:
    source: str
    latency: float
    position: int | None = None


def needle_stop(trace, direction):
    """Measure the end of a moving sweep from frame timestamps relative to dispatch."""
    if len(trace) < 3 or direction not in (-1, 1):
        return None
    stamps = [stamp for stamp, _ in trace]
    intervals = [b - a for a, b in zip(stamps, stamps[1:])]
    if (
        stamps[0] <= 0
        or stamps[-1] > MAX_CAST_LATENCY
        or min(intervals) <= 0
        or max(intervals) > 2 * median(intervals)
    ):
        return None
    hidden = trace[-1][1] == trace[-2][1] == "hidden"
    visible = trace[:-2] if hidden else trace
    if len(visible) < 2 or any(not isinstance(x, int) for _, x in visible):
        return None
    # A repeated frame during motion is not a stop. Require a stationary tail
    # after forward travel and date it to its first frame, not its confirmation.
    last = visible[-1][1]
    start = len(visible) - 1
    while start and abs(visible[start - 1][1] - last) <= 1:
        start -= 1
    if not start or (last - visible[0][1]) * direction <= 1:
        return None
    if any((b - a) * direction < -1 for (_, a), (_, b) in zip(visible, visible[1:])):
        return None
    if len(visible) - start >= 3:
        return NeedleStop("stop", visible[start][0], last)
    if hidden and start == len(visible) - 1:
        # Some animations remove the scale while it is still moving. Keep this
        # interval estimate separate from directly observed stationary positions.
        return NeedleStop("disappearance", (visible[-1][0] + trace[-2][0]) / 2)
    return None


@dataclass
class CastTiming:
    """Rolling measured response, scoped to a single device stream."""

    recent: deque[NeedleStop] = field(default_factory=lambda: deque(maxlen=7))
    focus: deque[float] = field(default_factory=lambda: deque(maxlen=31))

    def observe(self, sample: NeedleStop):
        if 0 < sample.latency <= MAX_CAST_LATENCY:
            self.recent.append(sample)

    def estimate(self, opening):
        for source in ("stop", "disappearance"):
            values = [s.latency for s in self.recent if s.source == source]
            if values:
                # Filter relative to observed jitter. The raw window still moves
                # with a persistent change in device or game performance.
                centre = median(values)
                mad = median(abs(x - centre) for x in values)
                return median(x for x in values if abs(x - centre) <= 3 * mad), source
        return opening, "opening"


def sweep_issue(stamps, age, focus, usual_focus):
    """Wait for a clean stretch of video and a normal ADB round trip."""
    if len(stamps) < 5:
        return "warming_up"
    intervals = [b - a for a, b in zip(stamps, stamps[1:])]
    cadence = median(intervals)
    if any(not 0 < gap <= 2 * cadence for gap in intervals[-4:]):
        return "frame_gap"
    if not 0 <= age <= 2 * cadence:
        return "old_frame"
    if usual_focus and focus > usual_focus + max(cadence, usual_focus / 2):
        return "slow_focus"
    return None


def cast_delay(first, latest, elapsed, latency):
    """Seconds from the second frame timestamp to dispatching the tap."""
    if latency is None or not 0 < latency <= MAX_CAST_LATENCY:
        return None
    if not latest or abs(first["target"] - latest["target"]) > 4:
        return None
    if not 0.03 <= elapsed <= 0.19:
        return None
    delta = latest["needle"] - first["needle"]
    remaining = latest["target"] - latest["needle"]
    speed = abs(delta / elapsed)
    # Reject reversals and inconsistent samples. Predict on the long approach,
    # away from the turn, where the needle travels at about 330 preview px/s.
    if delta * remaining <= 0 or not 265 <= speed <= 390:
        return None
    if not 85 <= abs(remaining) <= 144:
        return None
    # Two frames are noisy at 20 fps. Blend with the measured sweep speed.
    velocity = 0.8 * SWEEP_SPEED + 0.2 * speed
    return abs(remaining) / velocity - latency


def cast_center(previous, latest, elapsed, latency):
    """Re-estimate dispatch time from the approach after the focus check."""
    if latency is None or not 0 < latency <= MAX_CAST_LATENCY:
        return None
    if not previous or not latest or abs(previous["target"] - latest["target"]) > 4:
        return None
    if not 0.06 <= elapsed <= 0.45:
        return None
    delta = latest["needle"] - previous["needle"]
    remaining = latest["target"] - latest["needle"]
    speed = abs(delta / elapsed)
    if delta * remaining <= 0 or not 265 <= speed <= 390:
        return None
    return abs(remaining) / ((speed + SWEEP_SPEED) / 2) - latency


def cast_on_target(previous, latest, elapsed, age, latency):
    """Both projections must still be close to the centre at dispatch."""
    if not 0 <= age <= 0.06 or cast_center(previous, latest, elapsed, latency) is None:
        return False
    remaining = abs(latest["target"] - latest["needle"])
    speed = abs(latest["needle"] - previous["needle"]) / elapsed
    return all(
        abs(remaining - velocity * (age + latency)) <= 3 for velocity in (SWEEP_SPEED, speed)
    )


@dataclass
class Line:
    """Learn the stop with the reel released, before the first pull."""

    sample: int | None = None
    floor: int | None = None
    measurements: dict[str, list[float]] = field(default_factory=dict)

    @property
    def rates(self):
        return {color: round(median(values), 1) for color, values in self.measurements.items()}

    def learn(self, samples):
        """Use long same-color intervals to reduce rounding errors in the gauge."""
        start = previous = None
        for stamp, color, tension in samples:
            if previous and (
                previous[1] != color or stamp - previous[0] > 0.12 or tension is None
            ):
                self._measure(start, previous)
                start = previous = None
            if color and tension is not None:
                previous = stamp, color, tension
                start = start or previous
        if previous:
            self._measure(start, previous)

    def _measure(self, start, end):
        elapsed = end[0] - start[0]
        if elapsed < 0.24:
            return
        rate = (end[2] - start[2]) / elapsed
        if 3 <= rate <= 100:
            self.measurements.setdefault(start[1], []).append(rate)

    def observe(self, tension):
        if self.floor is None:
            if self.sample is not None and abs(tension - self.sample) <= 1:
                self.floor = min(tension, self.sample)
            self.sample = tension
        elif tension < self.floor:
            self.floor = tension
        return self.floor

    def rarity(self, cost):
        if cost != 1 or self.floor is None:
            return None
        if 15 <= self.floor <= 21:
            return "Rare"
        if 31 <= self.floor <= 38:
            return "Epic"
        # Great Rod on Peaceful Lake stops near 50%.
        if 46 <= self.floor <= 55:
            return "Legendary"
        return None


def release_line(color, tension, rates=None, latency=0.17):
    """Aim for a peak near 92% including touch-up and capture latency."""
    if tension is None or color not in {"green", "yellow", "red"}:
        return True
    # A red interval can start immediately after this frame, even on green.
    # Use the fastest measured color, with a red baseline and jitter margin.
    worst = max(40, max((rates or {}).values(), default=0)) + 4
    return tension + worst * latency >= 92


def pull_ms(view):
    """Estimate time to peak only when ready to start a new pull.

    Live feedback ends the touch. Start early enough for
    verification and dispatch to finish before the line reaches its stop.
    """
    floor = view.get("floor")
    tension = view["tension"]
    color = view.get("color")
    if floor is None or not view.get("distance") or color not in RISE[None]:
        return 0
    if tension > floor + 5 + FALL_PER_SECOND * 0.40 or tension >= 75:
        return 0
    rate = view.get("rates", {}).get(color, RISE.get(view.get("rarity"), RISE[None])[color])
    return int(1000 * (92 - tension) / rate)


@dataclass
class FishingRewards:
    """Track one sweep of the event menus, including empty Claim All taps."""

    checked: set[str] = field(default_factory=set)
    pressed: str | None = None

    def apply(self, action):
        if action == "aim":
            self.checked.clear()
            self.pressed = None
        elif action in {"claim_task", "claim_pass", "claim_ad_pack"}:
            self.pressed = action
        elif action in {"close_tasks", "close_pass", "close_packs"}:
            self.checked.add(action.removeprefix("close_"))
            self.pressed = None
        elif action == "claim_task_reward":
            self.pressed = None

    def next_menu(self, view):
        if "tasks" not in self.checked:
            return ("open_tasks", (245, 583)) if view.get("tasks") else (None, None)
        if "pass" not in self.checked and view.get("pass_button"):
            return "open_pass", (72, 583)
        if "packs" not in self.checked and view.get("packs_button"):
            return "open_packs", (44, 527)
        if view.get("bait") == 0:
            return "done", None
        return "open_lake", (159, 542)


def plan(view, series):
    screen = view["screen"]
    if series.phase in {"initial", "returning"}:
        return menu_action(view, series)
    if series.phase == "aiming" and screen == "aim":
        return "cast", REEL
    if series.phase == "playing":
        if screen == "tension" and pull_ms(view):
            return "reel", REEL
        if screen == "retry_fish":
            return "decline_retry", (159, 463 - layout_of(view).center)
        if screen in RESULTS:
            return screen, (159, 490)
    return None, None


def menu_action(view, series):
    screen = view["screen"]
    at_limit = series.bait_limit is not None and series.completed >= series.bait_limit
    if screen == "fishing_progress":
        return "claim_progress", (159, 490)
    if screen == "fishing_tasks":
        if view["ready"]:
            return "claim_task", (253, 292 - layout_of(view).center)
        return "close_tasks", (159, 622 - layout_of(view).center)
    if screen == "fishing_pass":
        if series.context.rewards.pressed == "claim_pass":
            return "close_pass", (32, 662)
        return "claim_pass", (267, 663)
    if screen == "fishing_packs":
        if view["available"] and series.context.rewards.pressed != "claim_ad_pack":
            return "claim_ad_pack", (246, 286 - layout_of(view).center)
        return "close_packs", (159, 613 - layout_of(view).center)
    if screen == "bait_reward":
        if series.context.rewards.pressed == "claim_task":
            return "claim_task_reward", (159, 490)
        if series.context.rewards.pressed in {"claim_pass", "claim_ad_pack"}:
            return "claim_event_reward", (159, 490)
    if "exchange" in view:
        exchange = Exchange.from_record(view["exchange"])
        if (
            screen not in {"lake", "fishing_event"}
            or exchange.remaining is None
            or exchange.used is not None
            or (screen == "fishing_event" and exchange.needs_visit(view, at_limit))
        ):
            return exchange.plan(view, at_limit=at_limit)
        if exchange.expected_bait is not None and view.get("bait") != exchange.expected_bait:
            return None, None
    if screen == "fishing_event":
        if view.get("bait") is None:
            return None, None
        if at_limit:
            return "done", None
        if view["bait"] == 0 or series.context.rewards.checked:
            return series.context.rewards.next_menu(view)
        if view.get("bait"):
            return "open_lake", (159, 542)
    if series.phase == "initial" and screen == "fishing_icon":
        return "open_fishing", (293, view["y"])
    if screen == "lake":
        if at_limit:
            return "leave_lake", (33, 662)
        return lake_action(view, series.context.checked_lakes)
    return None, None


def lake_action(view, checked_lakes):
    if view.get("bait") == 0:
        return "leave_lake", (33, 662)
    if view.get("bait", 0) > 0 and view.get("cost") == 1:
        # Peaceful Lake shows an enabled arrow even below the 60 kg gate.
        # Later gates may be higher. Probe each lake once per milestone.
        if (
            view.get("forward")
            and view.get("total_kg", 0) >= 60
            and view.get("map_name")
            and view["map_name"] not in checked_lakes
        ):
            return "next_lake", (275, 663)
        return "aim", REEL
    return None, None


class ExchangeStage(Enum):
    BROWSING = auto()
    SELECTING = auto()
    CONFIRMING = auto()
    WAITING_FOR_REWARD = auto()


@dataclass(frozen=True)
class BaitOffer:
    stock: int
    quantity: int | None

    def matches_maximum(self, stock, used):
        return (
            stock is not None
            and used is not None
            and self.stock == stock
            and self.quantity == min(stock, 20 - used)
        )


@dataclass
class Exchange:
    """Reserve one exchange per broken tackle until bait or the cast budget runs out."""

    remaining: int | None = None
    used: int | None = None
    stock: int | None = None
    expected_bait: int | None = None
    stage: ExchangeStage = ExchangeStage.BROWSING
    pending: int = 0
    purchased: int = 0

    @classmethod
    def from_record(cls, record):
        # Version-one journals represent the stage using two flags.
        fields = dict(record)
        confirming = fields.pop("confirming", False)
        maximum = fields.pop("max_selected", False)
        if confirming:
            fields["stage"] = ExchangeStage.CONFIRMING if maximum else ExchangeStage.SELECTING
        elif fields.get("used") is not None:
            fields["stage"] = ExchangeStage.WAITING_FOR_REWARD
        return cls(**fields)

    def record(self):
        return dict(
            remaining=self.remaining,
            used=self.used,
            stock=self.stock,
            expected_bait=self.expected_bait,
            pending=self.pending,
            confirming=self.stage in {ExchangeStage.SELECTING, ExchangeStage.CONFIRMING},
            max_selected=self.stage is ExchangeStage.CONFIRMING,
            purchased=self.purchased,
        )

    def needs_visit(self, view, at_limit):
        return self.remaining is None or (
            self.pending > 0 and (at_limit or view.get("bait") == 0)
        )

    def plan(self, view, *, at_limit=False):
        screen = view["screen"]
        if self.stage in {ExchangeStage.SELECTING, ExchangeStage.CONFIRMING}:
            if screen != "exchange_bait" or view.get("stock") != self.stock:
                return None, None
            if self.stage is ExchangeStage.SELECTING:
                return "select_max", (241, 359)
            offer = BaitOffer(view["stock"], view.get("quantity"))
            if offer.matches_maximum(self.stock, self.used):
                return "exchange_max", (159, 419)
            return None, None
        if screen == "bait_reward" and self.stage is ExchangeStage.WAITING_FOR_REWARD:
            if view.get("quantity", 1) == self.purchased:
                return "claim_bait", (159, 490)
            return None, None
        if screen == "exchange_shop":
            if self.used is None and view["stock"] < self.pending and view["used"] < 20:
                return None, None
            if self.used is not None and (view["used"], view["stock"]) != (
                self.used,
                self.stock,
            ):
                return None, None
            # A final batch can start with bait left. Always require a known balance.
            if self.used is None and (
                self.expected_bait is None or (self.expected_bait != 0 and not at_limit)
            ):
                return "leave_exchange", (32, 662)
            if view["used"] == 20 or view["stock"] == 0:
                return "leave_exchange", (32, 662)
            if view["offer"] and 0 <= view["used"] < 20 and view["stock"] > 0:
                return "select_bait", (
                    158 if view.get("middle") else 66,
                    340 - layout_of(view).top,
                )
            return None, None
        if self.used is not None:
            return None, None
        if screen == "fishing_event":
            if self.needs_visit(view, at_limit):
                if view.get("bait") is not None:
                    return "visit_exchange", (274, 534)
                return None, None
            return "open_lake", (159, 542)
        if screen == "lake" and self.remaining is None:
            return "leave_lake", (33, 662)
        return None, None

    def apply(self, view, action):
        if action == "visit_exchange":
            self.expected_bait = view["bait"]
        elif action == "select_bait":
            self.stage = ExchangeStage.SELECTING
            self.used, self.stock = view["used"], view["stock"]
        elif action == "select_max":
            self.stage = ExchangeStage.CONFIRMING
        elif action in {"exchange_max", "exchange_one"}:
            # Older journals record individual exchanges.
            self.purchased = view.get("quantity", 1)
            self.stage = ExchangeStage.WAITING_FOR_REWARD
            self.used += self.purchased
            self.stock -= self.purchased
            if self.expected_bait is not None:
                self.expected_bait += self.purchased
        elif action == "leave_exchange":
            available = 20 - view["used"]
            self.pending = min(available, view["stock"])
            self.remaining = available - self.pending
            self.used = self.stock = None
            self.stage = ExchangeStage.BROWSING
        elif action in {"aim", "open_tasks"}:
            self.expected_bait = None
        elif action == "escaped" and self.remaining:
            self.pending += 1
            self.remaining -= 1


@dataclass
class FishingContext:
    rewards: FishingRewards = field(default_factory=FishingRewards)
    checked_lakes: set[str] = field(default_factory=set)
    exchange: Exchange | None = None
    line: Line = field(default_factory=Line)
    bait_cost: int | None = None
    cast_grade: str | None = None
    let_go: bool | None = None


@dataclass
class FishingActivity:
    phase: str = "initial"
    completed: int = 0
    context: FishingContext = field(default_factory=FishingContext)
    bait_limit: int | None = None

    mode = "fishing"
    limit = None

    @property
    def attempts_used(self):
        return self.completed

    def reset_observation(self):
        self.context.cast_grade = None

    def apply(self, action, map_name=None, *, view=None):
        state = self.context
        view = view or {}
        if action in {"open_lake", "claim_progress"}:
            state.checked_lakes.clear()
        elif action == "next_lake" and map_name:
            state.checked_lakes.add(map_name)
        state.rewards.apply(action)
        if state.exchange and "exchange" in view:
            state.exchange = Exchange.from_record(view["exchange"])
            state.exchange.apply(view, action)
        elif state.exchange and action == "escaped":
            state.exchange.apply(view, action)
        if action == "aim":
            state.bait_cost = view.get("cost")
            self.phase = "aiming"
        elif action == "cast":
            self.phase = "playing"
            state.cast_grade = state.let_go = None
            state.line = Line()
        elif action == "reel":
            state.let_go = False
            state.line.floor = view.get("floor")
            state.line.learn(view.get("samples", ()))
        elif action in RESULTS:
            if self.phase == "playing":
                self.completed += 1
            self.phase = "returning"
        elif action == "done":
            self.phase = "done"
