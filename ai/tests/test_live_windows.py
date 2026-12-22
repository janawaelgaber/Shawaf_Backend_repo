"""Regression cases for the rolling stream adapter and the callback boundary."""
from uuid import uuid4

import numpy as np

from ai.contracts.packages import Detection, DetectionList
from ai.live import worker
from ai.live.rules import RuleGate
from ai.live.windows import RollingFrames
from ai.packages.event_stream import FireSamples, blank_window


def test_overlapping_windows_and_disconnect():
    stream = RollingFrames()
    img = np.zeros((20, 32, 3), dtype=np.uint8)
    windows = list(filter(None, (stream.append((i / 20, img)) for i in range(51))))
    assert [w.samples[-1][0] for w in windows] == [2, 2.5]
    assert [w.begin for w in windows] == [1, 11]
    assert len(windows[0].samples) == 40
    stream.append(None)
    assert not stream.items and stream.epoch != windows[-1].epoch
    stream.append((3, img))
    stream.append((5, img))
    assert len(stream.items) == 1
    stream.append((5.1, img[:10]))
    assert len(stream.items) == 1


def test_blank_and_static_scene_are_different():
    img = np.zeros((20, 32, 3), dtype=np.uint8)
    assert blank_window([img] * 10)
    img[:, :16] = 255
    assert not blank_window([img] * 10)


def test_overlapping_fire_sample_is_never_a_second_vote():
    cache = FireSamples()
    assert cache.fresh({1: .95, 3: .15}) == (1, .95)
    assert cache.fresh({1: .95, 3: .15}) is None
    assert cache.fresh({1: .95, 3: .15, 5: .2}) == (5, .2)
    assert FireSamples().fresh({1: .95}) == (1, .95)


def test_fire_priority_requires_confirmation_and_honors_cooldown():
    cid = uuid4()
    gate = RuleGate(cid, [dict(label=k, min_score=.6, min_duration_ms=500, cooldown_s=60)
                          for k in ("fire", "fall")])
    fall, fire = [Detection(camera_id=cid, frame_index=0, score=.9, label=k)
                  for k in ("fall", "fire")]

    def vote(t, *rows):
        return list(gate.confirmed(rows, t, two_votes=True))

    assert vote(0, fall, fall) == []
    assert vote(.5, fall, fire) == [fall]
    assert vote(1, fall, fire) == [fire]
    gate.last_sent["fire"] = 1
    assert vote(1.5, fall, fire) == []
    gate.interrupted()
    assert vote(70, fire) == []
    assert vote(70.2, fire) == []
    assert vote(70.5, fire) == [fire]


def test_cancelled_inference_cannot_emit_or_leave_votes(monkeypatch):
    camera = worker.seed_cameras("test")[0]
    gate = RuleGate(camera.camera_id, camera.rules)
    row = Detection(camera_id=camera.camera_id, frame_index=0, score=.99, label="fight")
    monkeypatch.setattr(worker, "detect_events", lambda *args: DetectionList(detections=[row]))
    stored = []
    monkeypatch.setattr(worker, "record_event", lambda *a, **kw: stored.append(a))
    worker.analyze(camera, gate, [(0, object())])
    assert gate.since
    worker.analyze(camera, gate, [(2, object())], current=lambda: False)
    assert not gate.since and not stored


def test_one_live_window_cannot_confirm_its_own_event(monkeypatch):
    camera = worker.seed_cameras("test")[0]
    camera.rules = [dict(label="fight", min_score=.7, min_duration_ms=1000, cooldown_s=60)]
    gate = RuleGate(camera.camera_id, camera.rules)
    rows = [Detection(camera_id=camera.camera_id, frame_index=i, score=.95, label="fight")
            for i in (0, 1)]
    monkeypatch.setattr(worker, "detect_events", lambda *args: DetectionList(detections=rows))
    stored = []
    monkeypatch.setattr(worker, "record_event", lambda *a, **kw: stored.append(a) or True)
    for t in (0, .5, 1):
        worker.analyze(camera, gate, [(t, object()), (t + 1, object())], window=object())
        assert len(stored) == (1 if t == 1 else 0)
