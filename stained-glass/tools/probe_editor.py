"""Collect redacted results from stock Inkscape using a disposable drawing."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import queue
import shutil
import statistics
import subprocess
import tempfile
import time

from stainedglass.catalogue import uid
from stainedglass.checkpoints import content_digest
from stainedglass.design import stamp
from stainedglass.editor import Bridge, CAPABILITIES, FileAdapter, isolated_profile, write_copy
from stainedglass.native_snapshots import ACTION, NativeSnapshots
from stainedglass.synchronization import Synchronizer

CANDIDATES = (
    "org.stainedglass.listen", "org.stainedglass.snapshot", ACTION, "org.stainedglass.apply.prefs",
    "org.stainedglass.pieceXactions", "select-by-id", "select-clear", "document-save",
)
ADDITIONAL = ("Automatic readback", "Snapshot while listening", "Undo", "Redo",
              "Disconnect", "Reconnect", "Saved file after edit")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", required=True)
    parser.add_argument("--launch", action="store_true", help="Open the disposable drawing for manual events")
    parser.add_argument("--automatic", action="store_true", help="Try read-only dispatch on a private D-Bus")
    parser.add_argument("--seconds", type=int, default=180, help="Seconds to observe the launched editor")
    parser.add_argument("--confirm-observations", action="store_true",
                        help="Record operator observations of Undo, Redo, focus and dirty state")
    parser.add_argument("--report", type=Path, help="Write a redacted JSON report to a new file")
    args = parser.parse_args()
    if args.seconds < 1 or ((args.automatic or args.confirm_observations) and not args.launch):
        parser.error("Use a positive observation time and add --launch when using --automatic")
    if args.report and args.report.exists():
        parser.error("Choose an unused report filename")
    directory = Path(tempfile.mkdtemp(prefix="glass-probe-"))
    profile = isolated_profile(directory / "profile")
    data = (Path(__file__).resolve().parent.parent / "fixtures" / "single.svg").read_bytes()
    session, document = uid(), uid()
    sample = write_copy(directory / "probe.svg", stamp(data, document, session))
    environment = dict(os.environ, INKSCAPE_PROFILE_DIR=str(profile))

    def run(*arguments):
        return subprocess.run([args.editor, *arguments], env=environment, capture_output=True,
                              text=True, timeout=25, check=True).stdout

    report = {
        "source": "stock executable; no replay",
        "version": None,
        "capabilities": dict.fromkeys((*CAPABILITIES, *ADDITIONAL), "untested"),
        "cli_actions": {}, "runtime_signatures": {}, "events": [], "latency": {},
        "observation_seconds": args.seconds if args.launch else 0,
        "gdbus_found": bool(shutil.which("gdbus")),
        "dbus_daemon_found": bool(shutil.which("dbus-daemon")),
    }
    try:
        report["version"] = run("--version").strip().splitlines()[0][:160]
        actions = {line.strip().split()[0].removeprefix("app.")
                   for line in run("--action-list").splitlines() if line.strip()}
        report["cli_actions"] = {name: name in actions for name in CANDIDATES}
        report["cli_readback_rows"] = len(run(str(sample), "--query-all").strip().splitlines())
        if args.launch:
            observe(args, environment, sample, session, document, report)
            if args.confirm_observations:
                for capability in ("Undo", "Redo", "Focus preserved", "Dirty state preserved",
                                   "No extra Undo entry from snapshot"):
                    try:
                        value = input(f"{capability} [pass/fail/untested]: ").strip().lower()
                    except EOFError:
                        value = ""
                    report["capabilities"][capability] = value if value in {"pass", "fail"} else "untested"
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        report["capabilities"]["Launch"] = "fail"
        report["outcome"] = "The selected executable did not complete a probe step"
    finally:
        result = json.dumps(report, indent=2)
        if args.report:
            write_copy(args.report, (result + "\n").encode("utf-8"))
        print(result, flush=True)
        if not args.launch:
            shutil.rmtree(directory)
    return int(report["capabilities"]["Launch"] == "fail")


def signature_table(native):
    available = {}
    for action in CANDIDATES:
        try:
            enabled, parameter = native.describe(action)
        except (RuntimeError, OSError):
            parameter = None
        available[action] = ({"enabled": enabled, "parameter": parameter}
                             if parameter is not None else "unavailable")
    return available


def observe(args, environment, sample, session, document, report):
    bridge = Bridge(session, document)
    native = None
    workers = ThreadPoolExecutor(max_workers=1)
    caps = report["capabilities"]
    try:
        tag = "sg" + session.replace("-", "")
        if args.automatic:
            try:
                native = NativeSnapshots.start(tag)
                environment["DBUS_SESSION_BUS_ADDRESS"] = native.address
            except (OSError, RuntimeError) as error:
                caps["Automatic readback"] = "fail"
                report["automatic_detail"] = str(error)
        environment.update(bridge.environment(), SG_WORKING=str(sample.resolve()))
        process = subprocess.Popen([args.editor, f"--app-id-tag={tag}", str(sample)], env=environment)
        print(f"Disposable drawing and profile are kept at {sample.parent}", flush=True)
        print("In Extensions → Stained Glass, run Connect drawing. Select one piece, then deselect.", flush=True)
        print("Move one piece. Run Sync drawing if automatic readback is unavailable. Undo and redo the move, "
              "with a snapshot after each step. Save, then close the drawing and reopen this same copy to reconnect.",
              flush=True)
        adapter = FileAdapter(document, sample, session=session)
        adapter.sync()
        sync = Synchronizer(adapter, dispatch=(lambda request: workers.submit(native, request)) if native else None)
        started = time.monotonic()
        last_edit, last_saved = None, adapter.saved_capture.hash
        snapshots, latencies = [], []
        signatures = None
        linked = False
        while time.monotonic() - started < args.seconds and process.poll() is None:
            if bridge.expire_listener():
                sync.invalidate(bridge.epoch)
                sync.disconnected()
                record(report, started, "heartbeat lost")
                caps["Disconnect"] = "pass"
            try:
                message = bridge.events.get(timeout=.1)
            except queue.Empty:
                message = None
            if message:
                operation, payload, epoch = message["op"], message["payload"], message["epoch"]
                if operation in {"snapshot", "piece_actions"}:
                    source = payload.get("source", "snapshot") if isinstance(payload, dict) else ""
                    sync.invalidate(epoch)
                    if source != "refresh" or sync.check_refresh_reply(epoch, message["request"]):
                        try:
                            data, selected = bridge.snapshot(message)
                        except (ValueError, TypeError, KeyError):
                            caps["Unsaved snapshot"] = "fail"
                            record(report, started, "snapshot verification failed")
                        else:
                            if bridge.confirm_epoch(
                                epoch, verify=lambda: sync.snapshot(data, epoch, source=source, request_id=message["request"]),
                            ):
                                caps["Launch"] = caps["Unsaved snapshot"] = "pass"
                                record(report, started, "verified snapshot", source=source, selected=len(selected))
                                if source == "listen":
                                    if linked and caps["Disconnect"] == "pass":
                                        caps["Reconnect"] = "pass"
                                    linked = True
                                    if native and not signatures:
                                        # Avoid competing with the first dispatch in the same pool.
                                        signatures = workers.submit(signature_table, native)
                                elif sync.connected:
                                    caps["Snapshot while listening"] = "pass"
                                if source == "refresh":
                                    caps["Automatic readback"] = "pass"
                                if last_edit is not None:
                                    latencies.append(round((time.monotonic() - last_edit) * 1000, 1))
                                    last_edit = None
                                fingerprint = content_digest(data)
                                if not snapshots or snapshots[-1] != fingerprint:
                                    snapshots.append(fingerprint)
                elif operation == "selection":
                    caps["Selection"] = "pass"
                    record(report, started, "selection", selected=len(bridge.selection(payload)))
                elif operation in {"invalidate", "resync"}:
                    caps["Live events"] = "pass"
                    last_edit = time.monotonic()
                    sync.invalidate(epoch)
                    record(report, started, operation, kind=payload)
                elif operation == "disconnect":
                    caps["Disconnect"] = "pass"
                    sync.invalidate(epoch)
                    sync.disconnected()
                    record(report, started, "listener ended")
            sync.poll()
            if sync.error:
                caps["Automatic readback"] = "fail"
                report["automatic_detail"] = sync.error
            if signatures and signatures.done():
                report["runtime_signatures"] = signatures.result()
            saved = adapter.sync()
            if saved and adapter.saved_capture.hash != last_saved:
                last_saved = adapter.saved_capture.hash
                caps["Saved file after edit"] = "pass"
                record(report, started, "verified saved file")
        # Do not infer that the actual user invoked Undo or Redo from XML order.
        # Report the authoritative state transitions for the tester to correlate.
        report["undo_redo_evidence"] = {
            "observed_A_B_A": any(a == c and a != b for a, b, c in zip(snapshots, snapshots[1:], snapshots[2:])),
            "observed_A_B_A_B": any(a == c and b == d and a != b
                                    for a, b, c, d in zip(snapshots, snapshots[1:], snapshots[2:], snapshots[3:])),
            "manual_check": "Mark Undo and Redo pass only after confirming actual actions and content on screen",
        }
        if latencies:
            report["latency"] = {"samples": len(latencies), "median_ms": statistics.median(latencies),
                                 "slowest_ms": max(latencies),
                                 "scope": "last observed edit to verified SVG; includes manual wait if used"}
        if caps["Launch"] == "untested" and process.poll() not in {None, 0}:
            caps["Launch"] = "fail"
    finally:
        bridge.close()
        if native:
            native.close()
        workers.shutdown(wait=False)


def record(report, started, event, **details):
    observation = {"elapsed_s": round(time.monotonic() - started, 3), "event": event, **details}
    if len(report["events"]) < 2000:
        report["events"].append(observation)
    print(json.dumps(observation), flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
