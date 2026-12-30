"""Coordinate authoritative readback, independently of Qt and native dispatch."""
from dataclasses import dataclass
import time
from uuid import uuid4


@dataclass(frozen=True)
class SnapshotRequest:
    id: str
    epoch: int
    expires: float


class Synchronizer:
    def __init__(self, adapter, *, clock=time.monotonic, quiet=.3, dispatch=None):
        self.adapter, self.clock, self.quiet = adapter, clock, quiet
        self.dispatch = dispatch
        self.epoch = 0
        self.deadline = None
        self.request = None
        self.job = None
        self.connected = False
        self.failed = False
        self.error = ""

    def invalidate(self, epoch):
        if epoch <= self.epoch:
            return
        self.epoch = epoch
        self.deadline = self.clock() + self.quiet
        if self.adapter.state != "Conflict":
            self.adapter.state = "Refresh pending" if self.can_dispatch else "Stale"

    @property
    def can_dispatch(self):
        return self.connected and self.dispatch is not None and not self.failed

    def disconnected(self):
        self.connected = False
        self.request = self.job = self.deadline = None
        # Keep the verified unsaved capture for inspection, even after disconnect.
        self.adapter.sync(choose_saved=self.adapter.live_capture is None)
        if self.adapter.state in {"Live", "Refresh pending", "Refreshing"}:
            self.adapter.state = "Stale"

    def snapshot(self, data, epoch, *, source, request_id):
        if source == "refresh":
            if not self.request or self.request.id != request_id:
                return False
            valid = self.request.epoch == epoch == self.epoch and self.clock() < self.request.expires
            self.request = self.job = None
            if not valid:
                return False
        elif epoch != self.epoch:
            return False
        elif source == "listen":
            self.connected = True
            self.failed = False
            self.error = ""
        elif self.request:
            # A manual capture can supersede the expected response, but keep
            # the dispatch in flight until it returns or times out.
            self.request = SnapshotRequest(self.request.id, -1, self.request.expires)
        if self.adapter.observe(data) is None:
            return False
        self.deadline = None
        return True

    def poll(self):
        """Start at most one dispatched effect. Its reply must arrive separately."""
        current = self.clock()
        if self.request:
            if self.job and self.job.done():
                try:
                    self.job.result()
                except (ValueError, OSError, RuntimeError):
                    self.fail("Automatic snapshot action unavailable or failed. Save in Inkscape.")
                    return
                self.job = None
            if current >= self.request.expires:
                self.fail("Automatic snapshot returned no verified SVG. Save in Inkscape.")
            return
        if (self.deadline is None or self.deadline > current or not self.can_dispatch
                or self.adapter.state == "Conflict"):
            return
        self.deadline = None
        self.request = SnapshotRequest(str(uuid4()), self.epoch, current + 5.)
        self.adapter.state = "Refreshing"
        try:
            self.job = self.dispatch(self.request.id)
        except (ValueError, OSError, RuntimeError):
            self.fail("Automatic snapshot action unavailable or failed. Save in Inkscape.")

    def fail(self, message):
        self.request = self.job = self.deadline = None
        self.failed, self.error = True, message
        if self.adapter.state == "Refreshing":
            self.adapter.state = "Stale"
