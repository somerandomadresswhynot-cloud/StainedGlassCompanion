"""Entry point copied with its descriptors to the isolated extensions directory."""
import argparse
import base64
import contextlib
import os
from pathlib import Path
import re
from urllib.parse import urlparse
from urllib.request import url2pathname
import socket
import sys
import threading
import uuid
from xml.etree import ElementTree as ET

if __package__:
    from .wire import Events, NS, SVG_LIMIT, digest, receive, send
else:
    from wire import Events, NS, SVG_LIMIT, digest, receive, send


def bound_path(path, expected):
    if not path or not expected:
        return False
    if path.startswith("file:"):
        parsed = urlparse(path)
        if parsed.netloc not in {"", "localhost"}:
            return False
        path = url2pathname(parsed.path)
    try:
        return Path(path).resolve(strict=True) == Path(expected).resolve(strict=True)
    except OSError:
        return False


def change(data, command, selected):
    if command.get("base") != digest(data):
        raise ValueError("Drawing changed. Request a new snapshot.")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    root = ET.fromstring(data, parser=parser)
    root.set(f"{{{NS}}}operation", str(uuid.UUID(command["request"])))
    if command["op"] not in {"select", "material", "hover", "restore_hover", "insert"}:
        raise ValueError("Unsupported operation")
    if command["op"] == "select":
        raise ValueError("Selection write requires a verified native action")
    if command["op"] == "insert":
        group = ET.fromstring(base64.b64decode(command["group"], validate=True))
        if group.tag != "{http://www.w3.org/2000/svg}g":
            raise ValueError("Expected an insertion group")
        root.append(group)
        return ET.tostring(root, encoding="utf-8")
    matches = [node for node in root.iter() if node.get(f"{{{NS}}}occ") == command["occ"]]
    if len(matches) != 1 or matches[0].get("id") not in selected:
        raise ValueError("Selected occurrence changed")
    node = matches[0]
    highlight = "{http://www.inkscape.org/namespaces/inkscape}highlight-color"
    saved = f"{{{NS}}}previous-highlight"
    if command["op"] == "material":
        node.set(f"{{{NS}}}material", str(uuid.UUID(command["material"])))
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", command["fill"]):
            raise ValueError("Invalid glass colour")
        node.set("fill", command["fill"])
        if "style" in node.attrib:
            node.set("style", ";".join(part for part in node.get("style").split(";")
                                      if part.split(":", 1)[0].strip() != "fill"))
    elif command["op"] == "hover" and saved not in node.attrib:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", command["color"]):
            raise ValueError("Invalid highlight colour")
        node.set(saved, node.get(highlight, ""))
        node.set(highlight, command["color"])
    elif command["op"] == "restore_hover" and saved in node.attrib:
        previous = node.attrib.pop(saved)
        if previous:
            node.set(highlight, previous)
        else:
            node.attrib.pop(highlight, None)
    return ET.tostring(root, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True)
    parser.add_argument("--request", default="")
    parser.add_argument("--id", action="append", default=[])
    parser.add_argument("svg")
    args, _ = parser.parse_known_args()
    session = os.environ["SG_SESSION"]
    token = os.environ["SG_TOKEN"]
    with open(args.svg, "rb") as stream:
        data = stream.read(SVG_LIMIT + 1)
    if len(data) > SVG_LIMIT or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("Unsafe or oversized drawing")
    # The scheduled effect has no user dialog. Refuse ambiguous targets
    # silently; the companion reports an absent verified reply.
    if args.mode == "refresh" and not args.request:
        return
    root = ET.fromstring(data)
    document = root.get(f"{{{NS}}}document")
    if root.get(f"{{{NS}}}session") != session or document != os.environ["SG_DOCUMENT"]:
        if args.mode == "refresh":
            return
        raise ValueError("This drawing is not bound to the companion session")
    if not bound_path(os.environ.get("DOCUMENT_PATH"), os.environ.get("SG_WORKING")):
        if args.mode == "refresh":
            return
        raise ValueError("Cannot verify the named working path. Save and Sync from the companion.")
    base = digest(data)
    sequence = 0
    exchange_lock = threading.Lock()

    def exchange(operation, payload):
        nonlocal sequence
        with exchange_lock:
            sequence += 1
            message = dict(version=1, session=session, document=document, token=token,
                           request=args.request or str(uuid.uuid4()), base=base, op=operation,
                           stream=stream_id, sequence=sequence, payload=payload)
            with socket.create_connection(("127.0.0.1", int(os.environ["SG_PORT"])), 2) as client:
                send(client, message)
                reply = receive(client)
            if not reply.get("ok"):
                raise ValueError("Companion rejected request. Sync and check the target.")
            return reply

    stream_id = str(uuid.uuid4())
    snapshot = dict(svg=base64.b64encode(data).decode("ascii"), selection=args.id,
                    source=args.mode)
    if args.mode == "refresh":
        uuid.UUID(args.request)
    mode = args.mode
    if mode == "refresh":
        with contextlib.suppress(OSError, ValueError, EOFError):
            exchange("snapshot", snapshot)
    elif mode in {"listen", "snapshot", "piece_actions"}:
        exchange("piece_actions" if mode == "piece_actions" else "snapshot", snapshot)
    if mode == "listen":
        stop = threading.Event()

        def heartbeat():
            while not stop.wait(2.):
                try:
                    exchange("heartbeat", None)
                except (OSError, EOFError, ValueError):
                    # stdin may be blocked indefinitely if the owner exits.
                    # Send no editor output and let Inkscape reap the helper.
                    os._exit(0)

        threading.Thread(target=heartbeat, daemon=True).start()
        parser = Events(exchange)
        try:
            while chunk := sys.stdin.buffer.read1(8192):
                parser.feed(chunk)
            parser.finish()
        finally:
            stop.set()
            with contextlib.suppress(OSError, ValueError, EOFError):
                exchange("disconnect", None)
    if mode == "apply":
        command = exchange("claim", {"selection": args.id})["command"]
        result = change(data, command, args.id)
        sys.stdout.buffer.write(result)
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, EOFError, KeyError) as error:
        sys.exit(str(error))
