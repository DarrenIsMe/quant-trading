"""UTC slot labels tied to a monotonic schedule."""

from datetime import timedelta

from market_data.models import EPOCH


class SampleSchedule:
    """Record one actual observation for the latest due slot, with no backfill."""

    def __init__(self, at, monotonic, interval):
        self.step = timedelta(seconds=interval)
        self.slot = EPOCH + ((at - EPOCH) // self.step + 1) * self.step
        self.due = monotonic + (self.slot - at).total_seconds()

    def take(self, monotonic):
        if monotonic < self.due:
            return None
        seconds = self.step.total_seconds()
        skipped = int((monotonic - self.due) // seconds)
        result = self.slot + skipped * self.step
        delay_ms = (monotonic - (self.due + skipped * seconds)) * 1_000
        self.slot = result + self.step
        self.due += (skipped + 1) * seconds
        return result, skipped, delay_ms
