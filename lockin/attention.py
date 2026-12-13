"""Monotonic distraction timers, alert episodes and live session totals."""

from dataclasses import dataclass, replace

from .config import Settings
from .gaze import State

GAZE_GRACE = 0.55
MAX_TICK_GAP = 0.50
PHONE_MAX_GAP = 0.90
PHONE_MISS_GRACE = 0.65


class PhoneGate:
    """Require a fresh positive inference at confirmation and tolerate one short miss."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.since: float | None = None
        self.last_sample: float | None = None
        self.last_positive: float | None = None
        self.misses = 0
        self.confirmed = False

    def clear(self) -> None:
        self.since = self.last_positive = None
        self.misses = 0
        self.confirmed = False

    def observe(self, stamp: float, positive: bool) -> None:
        if self.last_sample is not None and stamp <= self.last_sample:
            return
        if self.last_sample is not None and stamp - self.last_sample > PHONE_MAX_GAP:
            self.clear()
        self.last_sample = stamp
        if positive:
            if self.misses and self.last_positive is not None and stamp - self.last_positive > PHONE_MISS_GRACE:
                self.clear()
            if self.since is None:
                self.since = stamp
            self.last_positive = stamp
            self.misses = 0
            if stamp - self.since + 1e-9 >= self.seconds:
                self.confirmed = True
        elif self.since is not None:
            self.misses += 1
            if self.misses >= 2 or stamp - self.last_positive > PHONE_MISS_GRACE:
                self.clear()

    def status(self, now: float) -> tuple[bool, bool, float]:
        tolerance = PHONE_MISS_GRACE if self.misses else PHONE_MAX_GAP
        if self.last_positive is not None and now - self.last_positive > tolerance:
            self.clear()
        elapsed = 0.0 if self.since is None else self.last_positive - self.since
        return self.confirmed, self.since is not None, elapsed


@dataclass
class Totals:
    study: float = 0.0
    focused: float = 0.0
    distracted: float = 0.0
    away: float = 0.0
    uncertain: float = 0.0
    distractions: int = 0
    phones: int = 0
    focus_periods: int = 0
    longest_focus: float = 0.0

    @property
    def focus_percentage(self) -> float | None:
        return 100 * self.focused / self.study if self.study else None


@dataclass(frozen=True)
class Reading:
    state: State
    distraction_seconds: float
    recovery_seconds: float
    alert: str | None
    muted: bool
    totals: Totals
    phone_pending: bool


class Attention:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.totals = Totals()
        self.previous: State | None = None
        self.last_tick: float | None = None
        self.last_bad: float | None = None
        self.gaze_elapsed = 0.0
        self.recovery = 0.0
        self.recovery_eligible = False
        self.alert: str | None = None
        self.muted = False
        self.focus_run = 0.0
        self.last_focused: float | None = None

    def silence(self) -> None:
        if self.alert:
            self.muted = True

    def pause(self, now: float) -> None:
        if self.last_tick is not None:
            self._account(now)
        self.previous = None
        self.last_tick = self.last_bad = self.last_focused = None
        self.focus_run = self.gaze_elapsed = self.recovery = 0.0
        self.recovery_eligible = False
        self.alert = None
        self.muted = False

    def _bad(self, state: State | None) -> bool:
        return state is State.DISTRACTED or (state is State.AWAY and self.settings.away_alerts)

    def _account(self, now: float) -> float:
        if self.last_tick is None:
            return 0.0
        elapsed = max(0.0, now - self.last_tick)
        observed = min(elapsed, MAX_TICK_GAP)
        self.totals.study += elapsed
        self.totals.uncertain += elapsed - observed
        if self.previous is State.FOCUSED:
            self.totals.focused += observed
            if not self.focus_run and observed:
                self.totals.focus_periods += 1
            self.focus_run += observed
            self.totals.longest_focus = max(self.totals.longest_focus, self.focus_run)
        elif self.previous is State.PHONE or self._bad(self.previous):
            self.totals.distracted += observed
        elif self.previous is State.AWAY:
            self.totals.away += observed
        else:
            self.totals.uncertain += observed
        return elapsed

    def update(self, now: float, gaze: State, phone: bool = False, pending: bool = False,
               phone_seconds: float = 0.0, phone_fresh: bool = True) -> Reading:
        elapsed = self._account(now)
        continuous = elapsed <= MAX_TICK_GAP
        state = State.PHONE if phone else gaze

        long_focus_gap = (
            self.previous is State.UNCERTAIN and self.last_focused is not None
            and now - self.last_focused > GAZE_GRACE
        )
        if not continuous or long_focus_gap or state not in (State.FOCUSED, State.UNCERTAIN):
            self.focus_run = 0.0
        if state is State.FOCUSED:
            self.last_focused = now

        if state is State.PHONE and self.previous is not State.PHONE:
            self.totals.phones += 1
        if not continuous or self.last_bad is None or now - self.last_bad > GAZE_GRACE:
            self.gaze_elapsed = 0.0
            self.last_bad = None
        if self._bad(state):
            if continuous and self._bad(self.previous):
                self.gaze_elapsed += elapsed
            self.last_bad = now
        elif state is not State.UNCERTAIN:
            self.gaze_elapsed = 0.0
            self.last_bad = None

        cause = None
        if phone:
            cause = "Phone detected"
        elif self._bad(state) and self.gaze_elapsed > self.settings.gaze_seconds + 1e-9:
            cause = "Away from desk" if state is State.AWAY else "Looking away"
        if cause:
            if not self.alert:
                self.totals.distractions += 1
            self.alert = cause

        if self.alert and state is State.FOCUSED and not pending and phone_fresh:
            if continuous and self.recovery_eligible:
                self.recovery += elapsed
            else:
                self.recovery = 0.0
            if self.recovery + 1e-9 >= self.settings.recovery_seconds:
                self.alert = None
                self.muted = False
                self.recovery = 0.0
            self.recovery_eligible = True
        else:
            self.recovery = 0.0
            self.recovery_eligible = False

        self.last_tick = now
        self.previous = state
        return Reading(state, phone_seconds if pending else self.gaze_elapsed, self.recovery,
                       self.alert, self.muted, replace(self.totals), pending and not phone)
