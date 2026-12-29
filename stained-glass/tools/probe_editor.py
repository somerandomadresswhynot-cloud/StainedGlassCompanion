"""Probe stock Inkscape using a disposable fixture and private profile."""
import argparse
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import time

from stainedglass.catalogue import uid
from stainedglass.design import stamp
from stainedglass.editor import Bridge, CAPABILITIES, isolated_profile, write_copy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", required=True)
    parser.add_argument("--launch", action="store_true", help="Open a disposable fixture for manual testing")
    parser.add_argument("--seconds", type=int, default=120, help="Seconds to observe manual effects")
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp(prefix="glass-probe-"))
    profile = isolated_profile(directory / "profile")
    data = (Path(__file__).resolve().parent.parent / "fixtures" / "single.svg").read_bytes()
    session, document = uid(), uid()
    sample = write_copy(directory / "probe.svg", stamp(data, document, session))
    environment = os.environ.copy()
    environment["INKSCAPE_PROFILE_DIR"] = str(profile)

    def run(*arguments):
        return subprocess.run([args.editor, *arguments], env=environment, capture_output=True,
                              text=True, timeout=25, check=True).stdout

    try:
        version = run("--version").strip()
        actions = run("--action-list")
        coordinates = run(str(sample), "--query-all").strip().splitlines()
        candidates = ["org.stainedglass.listen", "org.stainedglass.snapshot", "org.stainedglass.apply",
                      "org.stainedglass.piece_actions", "select-by-id", "select-clear", "document-save"]
        report = {
            "version": version,
            "capabilities": dict.fromkeys(CAPABILITIES, "untested"),
            "registered_actions": {name: any(line.lstrip().startswith(name) for line in actions.splitlines())
                                   for name in candidates},
            "cli_readback_rows": len(coordinates),
            "gdbus_found": bool(shutil.which("gdbus")),
            "dbus_daemon_found": bool(shutil.which("dbus-daemon")),
        }
        print(json.dumps(report, indent=2), flush=True)
        if args.launch:
            observe(args, environment, sample, session, document)
    finally:
        if not args.launch:
            shutil.rmtree(directory)


def observe(args, environment, sample, session, document):
    bridge = Bridge(session, document)
    try:
        environment.update(bridge.environment(), SG_WORKING=str(sample.resolve()))
        tag = session.replace("-", "")
        process = subprocess.Popen([args.editor, f"--app-id-tag=sg{tag}", str(sample)], env=environment)
        print(f"Disposable drawing and profile are kept at {sample.parent}", flush=True)
        print("Run Connect drawing, select and edit, then run Sync drawing while listening.", flush=True)
        deadline = time.monotonic() + args.seconds
        while time.monotonic() < deadline and process.poll() is None:
            try:
                message = bridge.events.get(timeout=.5)
            except queue.Empty:
                continue
            if message["op"] in {"snapshot", "piece_actions"}:
                data, selection = bridge.snapshot(message)
                print(f"Verified snapshot with {len(selection)} selected handles and {len(data)} XML bytes", flush=True)
            elif message["op"] == "selection":
                print(f"Selection event with {len(message['payload'])} handles", flush=True)
            elif message["op"] == "invalidate":
                print("Edit event requires fresh readback", flush=True)
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
