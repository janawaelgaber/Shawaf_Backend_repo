"""Phase 1 media and camera checks. Never contact a real camera or an AI service."""

from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from ai.contracts.packages import Detection, LiveLabel
from ai.live import source, worker
from ai.live.rules import RuleGate
from ai.media.clips import cut
from ai.media.probe import InvalidVideo, probe


def test_real_probe_and_cut(tmp_path):
    assert probe(source.SAMPLE).duration_ms == 35000
    dest = tmp_path / "result.mp4"
    cut(source.SAMPLE, dest, 23100, 25400)
    info = probe(dest)
    assert info.duration_ms == 2300
    assert (info.width, info.height, info.codec) == (1280, 720, "h264")


def test_corrupt_input(tmp_path):
    video = tmp_path / "bad.mp4"
    video.write_bytes(b"not a video")
    with pytest.raises(InvalidVideo):
        probe(video)


def test_fixture_frames_are_in_memory():
    camera = source.FrameSource(uuid4(), 1)
    frames = camera.frames(None, Event())
    _, image = next(frames)
    assert camera.open and image.shape == (180, 320, 3)
    frames.close()
    assert not camera.open


def test_lost_rtsp_reconnects_with_backoff(monkeypatch):
    camera = source.FrameSource(uuid4(), 2)
    real_open = source.av.open
    opened = Mock(side_effect=[OSError(), OSError(), real_open(str(source.SAMPLE))])
    monkeypatch.setattr(source.av, "open", opened)
    stop = Mock()
    stop.is_set.return_value = False
    url = "rtsp://camera.example.test/video"
    frames = camera.frames(url, stop)
    assert next(frames) is None and not camera.open
    assert next(frames) is None and not camera.open
    assert next(frames)[1].shape == (180, 320, 3)
    assert opened.call_args.args == (url,)
    assert camera.open
    assert [c.args[0] for c in stop.wait.call_args_list] == [1, 2]
    frames.close()


def test_no_arbitrary_file_source():
    with pytest.raises(ValueError):
        next(source.FrameSource(uuid4(), 1).frames("file:///untrusted", Event()))


def test_registry_seeds():
    a, b = worker.seed_cameras("live-test")
    assert a.camera_id != b.camera_id and a.organization_id == b.organization_id
    assert a.rtsp_url is None and len(a.rules) == 5


def test_camera_thresholds_duration_and_cooldown():
    camera_id = uuid4()
    gate = RuleGate(camera_id, [
        dict(label="fight", min_score=.7, min_duration_ms=1000, cooldown_s=60)
    ])
    event = Detection(camera_id=camera_id, label="fight", score=.7, frame_index=0)
    assert not list(gate.confirmed([event], 0))
    for changes in [{"score": .69}, {"label": LiveLabel.FALL}, {"camera_id": uuid4()}]:
        assert not list(gate.confirmed([event.model_copy(update=changes)], 1))
    assert not list(gate.confirmed([event], 2))
    gate.interrupted()
    assert not list(gate.confirmed([event], 3))
    assert list(gate.confirmed([event, event], 4)) == [event]
    gate.last_sent["fight"] = 4
    assert not list(gate.confirmed([event], 63.99))
    assert list(gate.confirmed([event], 64)) == [event]


def test_unconnected_does_not_raise_alert(monkeypatch):
    camera = worker.seed_cameras("test")[0]
    monkeypatch.setenv("PACKAGE_MODE", "unconnected")
    record = Mock()
    monkeypatch.setattr(worker, "record_event", record)
    worker.analyze(camera, RuleGate(camera.camera_id, camera.rules), [(0, object())], fixture=True)
    record.assert_not_called()


def test_one_decision_per_window_preserves_duration_and_cooldown(monkeypatch):
    """The real package reports at most one hit in an entire frame window."""
    from ai.contracts.packages import DetectionList

    camera = worker.seed_cameras("test")[0]
    camera.rules = [dict(label="fight", min_score=.7, min_duration_ms=1000, cooldown_s=60)]
    gate = RuleGate(camera.camera_id, camera.rules)
    record = Mock(return_value=True)
    monkeypatch.setattr(worker, "record_event", record)

    def window(t, score=.9, index=7):
        hits = [] if score is None else [
            Detection(camera_id=camera.camera_id, label="fight", score=score, frame_index=index)
        ]
        monkeypatch.setattr(worker, "detect_events", lambda *_: DetectionList(detections=hits))
        worker.analyze(camera, gate, [(t+i/16, object()) for i in range(8)])

    window(0)
    window(.5, None)
    window(1)
    window(1.5, .69)
    window(2)
    window(2.5, index=8)
    window(3)
    window(3.5)
    record.assert_not_called()
    window(4)
    record.assert_called_once()
    window(4.5)
    record.assert_called_once()
