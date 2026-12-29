"""Saved-file capture and isolated, explicitly bound editor sessions."""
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


def read_svg(path):
    from .geometry import parse_svg

    path = Path(path)
    before = path.stat()
    with path.open("rb") as stream:
        data = stream.read(SVG_LIMIT + 1)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_ino, after.st_size, after.st_mtime_ns
    ):
        raise ValueError("File changed during reading")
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


class FileAdapter:
    def __init__(self, document, path, clock=time.monotonic):
        self.document, self.path, self.clock = document, Path(path), clock
        self.capture = None
        self.generation = 0
        self.state = "On save"
        self.error = ""
        self.last_verified = None

    def sync(self):
        try:
            data = read_svg(self.path)
        except (OSError, ValueError) as error:
            self.state, self.error = "Conflict", str(error)
            return None
        self.state, self.error = "On save", ""
        return self.observe(data)

    def observe(self, data):
        self.last_verified = time.time()
        key = digest(data)
        if self.capture is None or key != self.capture.hash:
            self.generation += 1
            self.capture = Capture(self.document, self.generation, data, key, self.clock(), True)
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

    def __init__(self, session, document):
        self.session, self.document = session, document
        self.token = secrets.token_urlsafe(32)
        self.events = queue.Queue(64)
        self.last_sequence = {}
        self.seen = set()
        self.pending = {}
        self.lock = threading.Lock()
        self.stale = threading.Event()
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
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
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
            self.stale.set()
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
                self.stale.set()
                return {"ok": False}
            if len(self.seen) >= 16384 or len(self.last_sequence) >= 4096:
                self.stale.set()
                return {"ok": False}
            self.last_sequence[stream] = sequence
            self.seen.add(request)
            if operation == "claim":
                command = self.pending.pop(request, None)
                if (command and command["base"] == message.get("base")
                        and time.monotonic() <= command.get("expires", float("inf"))
                        and not self.stale.is_set()):
                    return {"ok": True, "command": command}
                return {"ok": False}
            message.pop("token")
            try:
                self.events.put_nowait(message)
            except queue.Full:
                self.stale.set()
                return {"ok": False}
        return {"ok": True}

    def snapshot(self, message):
        from .geometry import parse_svg

        payload = message["payload"]
        data = base64.b64decode(payload["svg"], validate=True)
        root = parse_svg(data)
        if (root.get(f"{{{NS}}}document"), root.get(f"{{{NS}}}session"), digest(data)) != (
            self.document, self.session, message["base"]
        ):
            self.stale.set()
            raise ValueError("Snapshot identity disagrees with the managed drawing")
        return data, payload["selection"]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def isolated_profile(directory):
    extensions = Path(directory) / "extensions"
    extensions.mkdir(parents=True, exist_ok=True)
    for path in Path(__file__).with_name("helpers").iterdir():
        if path.suffix in {".inx", ".py"}:
            shutil.copyfile(path, extensions / path.name)
    return extensions.parent
