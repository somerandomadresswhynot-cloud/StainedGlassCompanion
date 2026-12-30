from concurrent.futures import Future

import pytest

from stainedglass.design import blank, stamp
from stainedglass.editor import FileAdapter, write_copy
from stainedglass.geometry import xml
from stainedglass.synchronization import Synchronizer


def controlled(tmp_path):
    now = [0.]
    data = stamp(xml(blank()), "draft", "session")
    path = write_copy(tmp_path / "saved.svg", data)
    adapter = FileAdapter("draft", path, lambda: now[0], session="session")
    adapter.sync()
    requests = []

    def dispatch(request):
        result = Future()
        requests.append((request, result))
        return result

    sync = Synchronizer(adapter, clock=lambda: now[0], dispatch=dispatch)
    assert sync.snapshot(data, 0, source="listen", request_id="connect")
    return sync, now, requests, data


def test_ten_edits_produce_one_refresh_and_only_reply_confirms(tmp_path):
    sync, now, requests, original = controlled(tmp_path)
    for index in range(10):
        now[0] = index * .05
        sync.invalidate(index + 1)
        sync.poll()
    now[0] = .749
    sync.poll()
    assert not requests
    now[0] = .751
    sync.poll()
    request, job = requests[0]
    job.set_result(None)
    sync.poll()
    assert len(requests) == 1 and sync.adapter.state == "Refreshing"
    assert sync.adapter.capture.data == original
    changed = stamp(xml(blank(100, 80)), "draft", "session")
    assert not sync.snapshot(changed, 10, source="refresh", request_id="unrelated")
    assert sync.snapshot(changed, 10, source="refresh", request_id=request)
    assert sync.adapter.capture.data == changed and sync.adapter.state == "Live"


def test_reply_superseded_by_an_edit_and_failed_dispatch_does_not_loop(tmp_path):
    sync, now, requests, original = controlled(tmp_path)
    sync.invalidate(1)
    now[0] = .31
    sync.poll()
    sync.invalidate(2)
    request, _ = requests[0]
    changed = stamp(xml(blank(100, 80)), "draft", "session")
    assert not sync.snapshot(changed, 2, source="refresh", request_id=request)
    assert sync.adapter.capture.data == original
    now[0] = .62
    sync.poll()
    assert len(requests) == 2
    requests[-1][1].set_exception(RuntimeError("effect unavailable"))
    sync.poll()
    assert sync.failed and sync.error
    for change in range(3, 6):
        now[0] += 8
        sync.invalidate(change)
        sync.poll()
    assert len(requests) == 2
    assert sync.snapshot(changed, 5, source="listen", request_id="reconnected")
    assert not sync.failed


def test_automatic_dispatch_without_response_times_out_once(tmp_path):
    sync, now, requests, original = controlled(tmp_path)
    sync.invalidate(1)
    now[0] += .31
    sync.poll()
    requests[0][1].set_result(None)
    now[0] += 6.
    sync.poll()
    assert sync.failed and sync.adapter.capture.data == original
    sync.invalidate(2)
    now[0] += 20.
    sync.poll()
    assert len(requests) == 1


def test_saved_fallback_preserves_live_capture_and_accepts_new_save(tmp_path):
    sync, _, _, original = controlled(tmp_path)
    adapter = sync.adapter
    live = stamp(xml(blank(100, 80)), "draft", "session")
    assert sync.snapshot(live, 0, source="snapshot", request_id="snapshot")
    verified_live = adapter.capture
    assert adapter.sync() is verified_live
    assert adapter.saved_capture.data == original
    sync.invalidate(1)
    assert adapter.sync() is verified_live
    sync.disconnected()
    assert not sync.connected
    assert adapter.capture is verified_live and adapter.state == "Stale"
    newer = stamp(xml(blank(110, 90)), "draft", "session")
    adapter.path.write_bytes(newer)
    assert adapter.sync().data == newer
    assert adapter.live_capture is verified_live and adapter.state == "On save"
    assert not sync.snapshot(original, 0, source="listen", request_id="old")
    assert sync.snapshot(newer, 1, source="listen", request_id="new")


def test_heartbeat_expiry_and_sequence_loss_signal_new_epoch(tmp_path):
    import base64
    import uuid

    from stainedglass.editor import Bridge
    from stainedglass.helpers.wire import digest

    now = [0.]
    bridge = Bridge("session", "draft", clock=lambda: now[0])
    data = stamp(xml(blank()), "draft", "session")

    def send(op, sequence, payload=None):
        return bridge.accept(dict(op=op, sequence=sequence, request=str(uuid.uuid4()),
                                  stream="listener", document="draft", session="session",
                                  version=1, token=bridge.token, base=digest(data), payload=payload))

    try:
        assert send("snapshot", 1, dict(source="listen", svg=base64.b64encode(data).decode(), selection=[]))["ok"]
        assert bridge.confirm_epoch(1)
        assert send("heartbeat", 2)["ok"]
        assert not send("invalidate", 4)["ok"]
        assert bridge.epoch == 2 and bridge.stale.is_set()
        now[0] = 8.
        assert bridge.expire_listener()
        assert bridge.epoch == 3
    finally:
        bridge.close()


def test_gdbus_describe_parses_real_nested_result_and_requires_enabled_signature(monkeypatch):
    from stainedglass.native_snapshots import NativeSnapshots

    native = NativeSnapshots(None, None, None, "sgtest")
    monkeypatch.setattr(native, "call", lambda *_: "((true, signature 'a{ss}', @av []),)")
    assert native.signature() == "a{ss}"
    monkeypatch.setattr(native, "call", lambda *_: "((false, signature 'a{ss}', @av []),)")
    assert native.signature() is None


def dispatch_first_refresh(sync, now, requests):
    sync.invalidate(1)
    now[0] = .31
    sync.poll()
    request_id, job = requests[0]
    job.set_result(None)
    assert sync.adapter.state == "Refreshing"
    assert sync.request.expires == pytest.approx(5.31)
    return request_id, sync.request.expires


@pytest.mark.parametrize("delay", [.01, 0], ids=["late", "at-deadline"])
def test_expired_reply_before_poll_transitions_to_stale(tmp_path, delay):
    sync, now, requests, original = controlled(tmp_path)
    request_id, expires = dispatch_first_refresh(sync, now, requests)
    capture = sync.adapter.capture
    generation = sync.adapter.generation
    last_verified = sync.adapter.last_verified
    late = stamp(xml(blank(100, 80)), "draft", "session")

    now[0] = expires + delay
    assert not sync.snapshot(late, 1, source="refresh", request_id=request_id)
    assert sync.adapter.state == "Stale"
    assert sync.request is None and sync.job is None and sync.deadline is None
    assert sync.failed and sync.error == "Automatic snapshot returned no verified SVG. Save in Inkscape."
    assert sync.adapter.capture is capture and capture.data == original
    assert sync.adapter.generation == generation
    assert sync.adapter.last_verified == last_verified

    for _ in range(100):
        now[0] += 1
        sync.poll()
    assert len(requests) == 1 and sync.adapter.state == "Stale"


def test_reply_just_before_expiration_is_authoritative(tmp_path):
    sync, now, requests, _ = controlled(tmp_path)
    request_id, expires = dispatch_first_refresh(sync, now, requests)
    updated = stamp(xml(blank(100, 80)), "draft", "session")

    now[0] = expires - .001
    assert sync.snapshot(updated, 1, source="refresh", request_id=request_id)
    assert sync.adapter.state == "Live" and sync.adapter.capture.data == updated
    assert sync.request is None and sync.job is None and sync.deadline is None
    assert sync.can_dispatch and not sync.error


@pytest.mark.parametrize("reply_first", [True, False], ids=["reply-first", "poll-first"])
def test_expired_reply_superseded_by_edit_preserves_new_refresh(tmp_path, reply_first):
    sync, now, requests, original = controlled(tmp_path)
    request_id, expires = dispatch_first_refresh(sync, now, requests)
    now[0] += .1
    sync.invalidate(2)
    deadline = sync.deadline
    old = stamp(xml(blank(100, 80)), "draft", "session")

    now[0] = expires + .01
    if not reply_first:
        sync.poll()
    assert not sync.snapshot(old, 1, source="refresh", request_id=request_id)
    assert sync.adapter.capture.data == original
    assert sync.adapter.state == "Refresh pending"
    assert sync.deadline == deadline and sync.can_dispatch and not sync.error

    sync.poll()
    new_request, job = requests[1]
    job.set_result(None)
    updated = stamp(xml(blank(120, 95)), "draft", "session")
    assert sync.snapshot(updated, 2, source="refresh", request_id=new_request)
    assert sync.adapter.state == "Live" and sync.adapter.capture.data == updated


@pytest.mark.parametrize("reply_first", [True, False], ids=["reply-first", "poll-first"])
def test_expired_reply_superseded_by_manual_capture_preserves_freshness(tmp_path, reply_first):
    sync, now, requests, original = controlled(tmp_path)
    request_id, expires = dispatch_first_refresh(sync, now, requests)
    manual = stamp(xml(blank(120, 95)), "draft", "session")
    assert sync.snapshot(manual, 1, source="snapshot", request_id="manual")
    capture, last_verified = sync.adapter.capture, sync.adapter.last_verified

    now[0] = expires + .01
    if not reply_first:
        sync.poll()
    assert not sync.snapshot(original, 1, source="refresh", request_id=request_id)
    assert sync.adapter.state == "Live" and sync.adapter.capture is capture
    assert capture.data == manual and sync.adapter.last_verified == last_verified
    assert sync.request is None and sync.job is None and sync.deadline is None
    assert sync.can_dispatch and not sync.error


def test_disconnected_session_ignores_delayed_refresh_reply(tmp_path):
    sync, now, requests, original = controlled(tmp_path)
    request_id, expires = dispatch_first_refresh(sync, now, requests)
    sync.disconnected()
    capture, state = sync.adapter.capture, sync.adapter.state

    now[0] = expires + .01
    assert not sync.snapshot(original, 1, source="refresh", request_id=request_id)
    sync.poll()
    assert not sync.connected and not sync.failed and not sync.error
    assert sync.adapter.capture is capture and sync.adapter.state == state
    assert len(requests) == 1


def test_saved_capture_recovers_after_expired_reply(tmp_path):
    sync, now, requests, original = controlled(tmp_path)
    request_id, expires = dispatch_first_refresh(sync, now, requests)
    now[0] = expires + .01
    assert not sync.snapshot(original, 1, source="refresh", request_id=request_id)
    assert sync.adapter.state == "Stale"

    saved = stamp(xml(blank(180, 95)), "draft", "session")
    previous_live = sync.adapter.live_capture
    sync.adapter.path.write_bytes(saved)
    capture = sync.adapter.sync()
    assert capture is sync.adapter.saved_capture and capture.data == saved
    assert sync.adapter.state == "On save"
    assert sync.adapter.live_capture is previous_live
    sync.poll()
    assert len(requests) == 1
