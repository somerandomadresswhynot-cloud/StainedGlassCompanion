"""Content fingerprints and the periodic recovery schedule."""
import time
from xml.etree import ElementTree as ET

from .geometry import INK, meta, parse_svg, svg
from .helpers.wire import digest

INTERVAL = 30.
SODIPODI = "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
VIEWPORT = {"zoom", "cx", "cy", "window-width", "window-height", "window-x", "window-y",
            "window-maximized", "current-layer"}


def content_digest(data):
    """Ignore known editor UI state while retaining artwork and manufacturing metadata."""
    root = parse_svg(data)
    for key in (meta("session"), meta("operation"), f"{{{SODIPODI}}}docname"):
        root.attrib.pop(key, None)
    for element in root.iter(f"{{{SODIPODI}}}namedview"):
        for key in VIEWPORT:
            element.attrib.pop(f"{{{INK}}}{key}", None)
        if element in root and not len(element) and set(element.attrib) <= {"id"}:
            root.remove(element)
    for metadata in root.iter(svg("metadata")):
        for node in metadata.iter():
            for child in list(node):
                if child.tag == "{http://purl.org/dc/elements/1.1/}date":
                    node.remove(child)
    for element in root.iter():
        if element.tag in {svg("svg"), svg("g"), svg("defs"), svg("metadata"), f"{{{SODIPODI}}}namedview"}:
            if element.text is not None and not element.text.strip():
                element.text = None
            for child in element:
                if child.tail is not None and not child.tail.strip():
                    child.tail = None
    return digest(ET.canonicalize(ET.tostring(root, encoding="unicode"), with_comments=True).encode())


class CheckpointSchedule:
    def __init__(self, interval=INTERVAL, clock=time.monotonic):
        self.interval, self.clock = interval, clock
        self.reset()

    def reset(self):
        self.deadline = self.clock() + self.interval

    def due(self):
        return self.clock() >= self.deadline
