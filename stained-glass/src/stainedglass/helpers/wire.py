"""Wire format shared by Inkscape's Python and the desktop."""
import hashlib
import json
import struct
from xml.parsers import expat

LIMIT = 12 * 1024 * 1024
SVG_LIMIT = 8 * 1024 * 1024
NS = "urn:stained-glass:1"
OPS = {"snapshot", "selection", "invalidate", "piece_actions", "claim", "applied", "resync", "disconnect", "heartbeat"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def receive(socket):
    def read(size):
        buffer = bytearray()
        while len(buffer) < size:
            chunk = socket.recv(min(size - len(buffer), 65536))
            if not chunk:
                raise EOFError("Connection closed in a frame")
            buffer.extend(chunk)
        return buffer

    size, = struct.unpack("!I", read(4))
    if size < 2 or size > LIMIT:
        raise ValueError("Invalid frame size")
    result = json.loads(read(size).decode("utf-8"))
    if not isinstance(result, dict):
        raise ValueError("Invalid message")
    return result


def send(socket, message):
    data = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode()
    if len(data) > LIMIT:
        raise ValueError("Message exceeds frame limit")
    socket.sendall(struct.pack("!I", len(data)) + data)


MUTATIONS = frozenset({
    "add", "delete", "attribute_change", "content_change", "order_change", "element_name_change",
})
EVENT_LIMIT = 256 * 1024


class Events:
    """Incremental reader for the consecutive XML records written by PreviewObserver."""

    def __init__(self, emit):
        self.emit = emit
        self.depth = 0
        self.selection = []
        self.kind = None
        self.resync = False
        self.boundary = len(b"<stream>")
        self.received = self.boundary
        self.parser = expat.ParserCreate()
        self.parser.StartElementHandler = self.start
        self.parser.EndElementHandler = self.end
        self.parser.CharacterDataHandler = self.characters
        self.parser.Parse(b"<stream>", False)

    def start(self, tag, attributes):
        self.depth += 1
        if self.depth > 32:
            raise ValueError("Invalid event depth")
        if self.depth == 2:
            if tag != "event" or self.parser.CurrentByteIndex - self.boundary > EVENT_LIMIT:
                raise ValueError("Invalid Inkscape event wrapper or size")
            self.kind = attributes.get("type")
            self.resync = self.kind not in MUTATIONS and self.kind != "updateSelection"
            self.selection = []
            # Some XML nodes have no editor ID. The effect still signals a
            # mutation, but an authoritative capture is required to recover it.
            key = {"add": "parent", "delete": "child", "attribute_change": "element-id",
                   "content_change": "element-id", "order_change": "element-id",
                   "element_name_change": "element-id"}.get(self.kind)
            if key and not attributes.get(key):
                self.resync = True
        elif self.kind == "updateSelection":
            identifier = attributes.get("id")
            if self.depth != 3 or tag != "selObj" or not identifier or len(identifier) > 1024:
                raise ValueError("Invalid selection entry or selection entry lacks ID")
            if len(self.selection) >= 4096:
                raise ValueError("Selection exceeds limit")
            self.selection.append(identifier)
        elif self.kind in MUTATIONS and self.kind != "add":
            self.resync = True

    def characters(self, data):
        if self.depth <= 2 and data.strip():
            raise ValueError("Unexpected text between event records")

    def end(self, tag):
        if self.depth == 2:
            if self.parser.CurrentByteIndex - self.boundary > EVENT_LIMIT:
                raise ValueError("Event exceeds limit")
            self.boundary = self.parser.CurrentByteIndex
            if self.resync:
                self.emit("resync", self.kind if self.kind in MUTATIONS else "unsupported")
            elif self.kind == "updateSelection":
                self.emit("selection", self.selection)
            else:
                # Undo and Redo use this formatter too. The attributes do not
                # establish a safe direction and transaction boundary for a patch.
                self.emit("invalidate", self.kind)
        self.depth -= 1

    def feed(self, chunk):
        try:
            for start in range(0, len(chunk), 8192):
                fragment = chunk[start:start + 8192]
                self.received += len(fragment)
                self.parser.Parse(fragment, False)
                if self.received - self.boundary > EVENT_LIMIT:
                    raise ValueError("Event exceeds limit")
        except (ValueError, expat.ExpatError) as error:
            self.emit("resync", "malformed")
            raise ValueError(str(error)) from error

    def finish(self):
        try:
            self.parser.Parse(b"</stream>", True)
        except expat.ExpatError as error:
            self.emit("resync", "incomplete")
            raise ValueError("Incomplete Inkscape event stream") from error
