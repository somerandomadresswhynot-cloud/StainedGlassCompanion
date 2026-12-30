"""Saved-file capture and isolated, explicitly bound editor sessions."""
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import base64
import contextlib
import hmac
import os
import queue
import secrets
import shutil
import socketserver
import tempfile
import threading
import time

from .helpers.wire import NS, OPS, SVG_LIMIT, digest, receive, send


CAPABILITIES = (
    "Launch", "Live events", "Selection", "Unsaved snapshot", "Selection write",
    "Group insertion", "Material change", "Remote save", "Drag import", "Node hover",
)


def write_copy(path, data):
    """Publish a complete new file without ever replacing an existing path."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".glass-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path


def read_svg(path, *, parse=True):
    path = Path(path)
    before = path.stat()
    with path.open("rb") as stream:
        data = stream.read(SVG_LIMIT + 1)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_ino, after.st_size, after.st_mtime_ns
    ):
        raise ValueError("File changed during reading")
    if parse:
        from .geometry import parse_svg

        parse_svg(data)
    return data


@dataclass(frozen=True)
class Capture:
    document: str
    generation: int
    data: bytes
    hash: str
    time: float
    verified: bool


def validated_drawing(data, document, session):
    from .geometry import parse_svg

    root = parse_svg(data)
    if root.get(f"{{{NS}}}document") != document:
        raise ValueError("Working SVG has a missing or different document ID")
    if root.get(f"{{{NS}}}session") != session:
        raise ValueError("Working SVG has a missing or different editor session")
    return root


class FileAdapter:
    """Keep verified live and saved captures independently for one managed path."""

    def __init__(self, document, path, clock=time.monotonic, *, session=None):
        self.document, self.path, self.clock = document, Path(path).absolute(), clock
        self.session = session
        self.capture = self.saved_capture = self.live_capture = None
        self.generation = 0
        self.state = "On save"
        self.error = ""
        self.disk_conflict = False
        self.last_verified = None
        self.saved_before_live = None
        self.disk_time = None

    def check_path(self):
        if self.path.resolve(strict=True) != self.path:
            raise ValueError("The managed working path now resolves to another file")

    def sync(self, *, choose_saved=False):
        try:
            self.check_path()
            data = read_svg(self.path, parse=False)
            validated_drawing(data, self.document, self.session)
        except (OSError, ValueError, RuntimeError) as error:
            self.disk_conflict = True
            self.state, self.error = "Conflict", str(error)
            return None
        self.disk_conflict = False
        self.error = ""
        key = digest(data)
        changed = not self.saved_capture or key != self.saved_capture.hash
        self.disk_time = time.time()
        if changed:
            self.saved_capture = self._make_capture(data, key)
        if (choose_saved or not self.capture or self.capture is not self.live_capture
                or (self.state != "Live" and changed and key != self.saved_before_live)):
            self.state = "On save"
            if self.capture and self.capture.hash == key:
                self.capture = self.saved_capture = self.capture
            elif self.capture and not changed:
                self.capture = self.saved_capture = self._make_capture(data, key)
            else:
                self.capture = self.saved_capture
            self.last_verified = self.disk_time
        elif self.state == "Conflict" and not self.disk_conflict:
            self.state = "Stale"
        return self.capture

    def _make_capture(self, data, key):
        self.generation += 1
        return Capture(self.document, self.generation, data, key, self.clock(), True)

    def observe(self, data):
        try:
            self.check_path()
            validated_drawing(data, self.document, self.session)
            if self.disk_conflict:
                raise ValueError("Recover the conflicted working path before accepting a live capture")
        except (ValueError, OSError, RuntimeError) as error:
            self.state, self.error = "Conflict", str(error)
            return None
        key = digest(data)
        if not self.capture or self.capture.hash != key:
            self.capture = self._make_capture(data, key)
        self.live_capture = self.capture
        self.saved_before_live = self.saved_capture.hash if self.saved_capture else None
        self.last_verified = time.time()
        self.state, self.error = "Live", ""
        return self.capture


class Schedule:
    intervals = {"checks": .3, "kpis": .5, "duplicates": 1., "suggestions": 2.}

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.pending = {}

    def invalidate(self):
        self.pending = {name: self.clock() + delay for name, delay in self.intervals.items()}

    def due(self):
        ready = [name for name, deadline in self.pending.items() if deadline <= self.clock()]
        for name in ready:
            del self.pending[name]
        return ready


class Bridge:
    """Accept only bounded, authenticated messages for the managed copy."""

    def __init__(self, session, document, *, clock=time.monotonic):
        self.session, self.document, self.clock = session, document, clock
        self.token = secrets.token_urlsafe(32)
        self.events = queue.Queue(64)
        self.last_sequence = OrderedDict()
        self.seen = OrderedDict()
        self.pending = {}
        self.lock = threading.Lock()
        self.stale = threading.Event()
        self.epoch = 0
        self.listener = None
        self.last_heartbeat = None
        self.identity_error = ""
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(2)
                try:
                    reply = owner.accept(receive(self.request))
                    send(self.request, reply)
                except (ValueError, OSError, EOFError, TypeError, RecursionError):
                    with contextlib.suppress(OSError):
                        send(self.request, {"ok": False})

        self.server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=.05), daemon=True)
        self.thread.start()

    def environment(self):
        return dict(SG_SESSION=self.session, SG_DOCUMENT=self.document, SG_TOKEN=self.token,
                    SG_PORT=str(self.server.server_address[1]))

    def accept(self, message):
        if not hmac.compare_digest(str(message.get("token", "")), self.token):
            return {"ok": False}
        if (message.get("version"), message.get("session"), message.get("document")) != (
            1, self.session, self.document
        ):
            with self.lock:
                if message.get("document") != self.document:
                    self.identity_error = "Live message names a different document"
                elif message.get("session") != self.session:
                    self.identity_error = "Live message names a different editor session"
                self.invalidate()
            return {"ok": False}
        operation, request = message.get("op"), message.get("request")
        stream, sequence = message.get("stream"), message.get("sequence")
        if (operation not in OPS or not isinstance(request, str) or len(request) > 100
                or not isinstance(stream, str) or len(stream) > 100 or type(sequence) is not int):
            return {"ok": False}
        with self.lock:
            if request in self.seen:
                return {"ok": operation != "claim"}
            if sequence != self.last_sequence.get(stream, 0) + 1:
                self.invalidate()
                return {"ok": False}
            self.last_sequence[stream] = sequence
            self.last_sequence.move_to_end(stream)
            if len(self.last_sequence) > 4096:
                self.last_sequence.popitem(last=False)
            self.seen[request] = None
            if len(self.seen) > 16384:
                self.seen.popitem(last=False)
            if stream == self.listener:
                self.last_heartbeat = self.clock()
            if operation == "heartbeat":
                return {"ok": stream == self.listener}
            if operation == "claim":
                command = self.pending.pop(request, None)
                if (command and command["base"] == message.get("base")
                        and time.monotonic() <= command.get("expires", float("inf"))
                        and not self.stale.is_set()):
                    return {"ok": True, "command": command}
                return {"ok": False}
            payload = message.get("payload")
            if operation == "snapshot" and isinstance(payload, dict) and payload.get("source") == "listen":
                # A new listener invalidates every capture from the prior stream.
                self.invalidate()
                self.listener = stream
                self.last_heartbeat = self.clock()
            elif operation in {"selection", "invalidate", "resync", "disconnect"}:
                if self.listener is not None and stream != self.listener:
                    return {"ok": False}
                if operation != "selection":
                    self.invalidate()
                    if operation == "disconnect":
                        self.listener = None
                        self.last_heartbeat = None
            message = {key: value for key, value in message.items() if key != "token"}
            message["epoch"] = self.epoch
            try:
                self.events.put_nowait(message)
            except queue.Full:
                self.invalidate()
                return {"ok": False}
        return {"ok": True}

    def expire_listener(self):
        with self.lock:
            if self.last_heartbeat is None or self.clock() - self.last_heartbeat <= 7.:
                return False
            self.listener = self.last_heartbeat = None
            self.invalidate()
            return True

    def invalidate(self):
        """Caller holds the bridge lock."""
        self.epoch += 1
        self.pending.clear()
        self.stale.set()

    def confirm_epoch(self, epoch, *, verify=None):
        """Only clear the stale flag for a capture accepted in the current epoch."""
        with self.lock:
            if epoch != self.epoch or (verify is not None and not verify()):
                return False
            self.identity_error = ""
            self.stale.clear()
            return True

    @staticmethod
    def selection(payload):
        if not isinstance(payload, list) or len(payload) > 4096 or any(
            not isinstance(key, str) or not key or len(key) > 1024 for key in payload
        ):
            raise ValueError("Invalid selected object IDs")
        return tuple(payload)

    def snapshot(self, message):
        payload = message["payload"]
        data = base64.b64decode(payload["svg"], validate=True)
        validated_drawing(data, self.document, self.session)
        if digest(data) != message["base"]:
            raise ValueError("Snapshot identity digest disagrees with the managed drawing")
        self.selection(payload["selection"])
        return data, payload["selection"]

    def close(self):
        def shutdown():
            self.server.shutdown()
            self.server.server_close()

        threading.Thread(target=shutdown, daemon=True).start()


def isolated_profile(directory):
    extensions = Path(directory) / "extensions"
    extensions.mkdir(parents=True, exist_ok=True)
    for path in Path(__file__).with_name("helpers").iterdir():
        if path.suffix in {".inx", ".py"}:
            shutil.copyfile(path, extensions / path.name)
    return extensions.parent
