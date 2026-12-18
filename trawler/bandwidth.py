"""Global download rate limiting, scheduled limits and monthly usage counting."""
import threading
import time
from datetime import datetime
from pathlib import Path


class RateLimiter:
    """Token bucket shared by every NNTP connection (0 = unlimited)."""

    def __init__(self, bytes_per_second=0):
        self._lock = threading.Lock()
        self._rate = max(0, int(bytes_per_second))
        self._allowance = float(self._rate)
        self._last = time.monotonic()

    @property
    def rate(self):
        with self._lock:
            return self._rate

    def set_rate(self, bytes_per_second):
        with self._lock:
            self._rate = max(0, int(bytes_per_second))
            self._allowance = float(self._rate)
            self._last = time.monotonic()

    def consume(self, nbytes):
        """Take nbytes from the bucket, sleeping briefly when it is empty."""
        if nbytes <= 0:
            return
        with self._lock:
            rate = self._rate
            if rate <= 0:
                return
            now = time.monotonic()
            elapsed = max(0.0, now - self._last)
            self._last = now
            self._allowance = min(float(rate), self._allowance + elapsed * rate) - nbytes
            deficit = -self._allowance
        if deficit > 0:
            time.sleep(deficit / rate)


# One limiter for the whole app: every connection draws from the same budget.
limiter = RateLimiter()


class UsageMeter:
    """Counts bytes read from the wire until the UI persists them."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = 0

    def add(self, nbytes):
        with self._lock:
            self._pending += max(0, int(nbytes))

    def peek(self):
        with self._lock:
            return self._pending

    def take(self):
        with self._lock:
            pending, self._pending = self._pending, 0
            return pending


meter = UsageMeter()


def is_night(now, night_start, night_end):
    """Whether ``now`` falls inside the night window (handles midnight)."""
    start = night_start.hour * 60 + night_start.minute
    end = night_end.hour * 60 + night_end.minute
    current = now.hour * 60 + now.minute
    if start == end:
        return False
    if start < end:
        return start <= current < end
    return current >= start or current < end


def parse_clock(value):
    hour, minute = str(value).split(":")[:2]
    # Clamp: a hand-edited config like "99:99" must not crash the timer.
    return datetime(
        2000, 1, 1, min(23, max(0, int(hour))), min(59, max(0, int(minute)))
    ).time()


def on_battery(power_supply="/sys/class/power_supply"):
    """True when the machine is running from a battery (Linux sysfs)."""
    root = Path(power_supply)
    try:
        for kind in root.glob("*/type"):
            if kind.read_text().strip().lower() != "battery":
                continue
            status = kind.with_name("status")
            if status.exists() and status.read_text().strip().lower() == "discharging":
                return True
    except OSError:
        return False
    return False


def effective_limit_kb(config, now=None):
    """The speed limit in KB/s that applies right now (0 = unlimited)."""
    if not config.get("speed_limit_enabled", False):
        return 0
    if config.get("schedule_enabled", False):
        current = (now or datetime.now()).time()
        if is_night(current, parse_clock(config.get("night_start", "01:00")),
                    parse_clock(config.get("night_end", "07:00"))):
            return max(0, int(config.get("night_limit_kb", 0)))
        return max(0, int(config.get("day_limit_kb", 0)))
    return max(0, int(config.get("speed_limit_kb", 0)))
