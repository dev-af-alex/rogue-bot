"""Total play time and idle timeout, including automatic combat without taps."""

from dataclasses import dataclass

from rogue_bot.bootstrap.messages import Message

SECONDS_PER_ATTEMPT = 20 * 60
MAX_IDLE_SECONDS = 120
COMBAT_SAMPLE_SECONDS = 3


@dataclass
class RunBudget:
    deadline: float = 0
    last_action: float = 0
    last_progress: float = 0
    combat_position: tuple[int, int | None] | None = None
    pending_round: int | None = None
    next_combat_sample: float = 0

    def start(self, now, limit):
        self.last_action = now
        self.deadline = now + SECONDS_PER_ATTEMPT * (limit or 1)

    def restart_fishing_timer(self, now):
        self.deadline = now + SECONDS_PER_ATTEMPT

    def exclude_pause(self, elapsed):
        self.last_action += elapsed
        self.last_progress += elapsed
        self.deadline += elapsed

    def check(self, now):
        if now >= self.deadline:
            raise RuntimeError(Message("time_limit"))
        if now - max(self.last_action, self.last_progress) >= MAX_IDLE_SECONDS:
            raise RuntimeError(Message("idle", seconds=MAX_IDLE_SECONDS))

    def action_taken(self, now):
        self.last_action = now
        self.combat_position = None
        self.pending_round = None
        self.next_combat_sample = now + COMBAT_SAMPLE_SECONDS

    def combat_sample_due(self, now: float) -> bool:
        return now >= self.next_combat_sample

    def observe_combat(self, position: tuple[int, int | None] | None, now: float) -> None:
        if not self.combat_sample_due(now):
            return
        self.next_combat_sample = now + COMBAT_SAMPLE_SECONDS
        pending, self.pending_round = self.pending_round, None
        if position is None:
            return
        if self.combat_position is None:
            self.combat_position = position
            return
        previous_round, previous_wave = self.combat_position
        current_round, wave = position
        # A single plausible OCR spike must not hide subsequent real progress.
        if current_round > previous_round + 1 and current_round != pending:
            self.pending_round = current_round
            self.next_combat_sample = now + 0.5
            return
        if current_round > previous_round:
            self.combat_position = position
            self.last_progress = now
        elif current_round == previous_round and wave is not None:
            # Some battles show only Round. Establish a wave baseline without
            # treating the appearance of the label itself as progress.
            if previous_wave is None or wave > previous_wave:
                self.combat_position = position
                if previous_wave is not None:
                    self.last_progress = now
