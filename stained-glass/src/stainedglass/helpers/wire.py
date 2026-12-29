"""Wire format shared by Inkscape's Python and the desktop."""
import hashlib
import json
import struct
from xml.parsers import expat

LIMIT = 12 * 1024 * 1024
SVG_LIMIT = 8 * 1024 * 1024
NS = "urn:stained-glass:1"
OPS = {"snapshot", "selection", "invalidate", "piece_actions", "claim", "applied"}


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


class Events:
    """Parse consecutive XML fragments, including records split across reads."""

    def __init__(self, emit):
        self.emit = emit
        self.depth = 0
        self.selection = []
        self.size = 0
        self.parser = expat.ParserCreate()
        self.parser.StartElementHandler = self.start
        self.parser.EndElementHandler = self.end
        self.parser.Parse(b"<stream>", False)

    def start(self, tag, attributes):
        self.depth += 1
        if self.depth > 32:
            raise ValueError("Invalid event depth")
        if self.depth == 2:
            self.selection = []
        if tag == "selObj":
            if not attributes.get("id"):
                raise ValueError("Selection entry lacks ID")
            self.selection.append(attributes["id"])

    def end(self, tag):
        if self.depth == 2:
            self.size = 0
            if tag == "updateSelection":
                self.emit("selection", self.selection)
            else:
                # Edit records, including Undo/Redo, require fresh readback.
                self.emit("invalidate", None)
        self.depth -= 1

    def feed(self, chunk):
        self.size += len(chunk)
        if self.size > 262144:
            raise ValueError("Event exceeds limit")
        self.parser.Parse(chunk, False)
