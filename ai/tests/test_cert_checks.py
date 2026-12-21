"""SCRUM-39, 47-52, 54, 55: the cert checks' records and pass rules. No model weights are loaded."""

import json
import sqlite3
import uuid

import pytest

from ai.contracts import check_events, check_index_models
from ai.contracts.packages import DetectionList

CAMERA_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")
FRAMES = [{"frame_index": i, "image": None} for i in range(10, 20)]


def answer(*detections):
    return DetectionList(detections=[
        {"camera_id": str(CAMERA_ID), "label": label, "score": score, "frame_index": index}
        for label, score, index in detections
    ])


# ---- events: registry min_score, as the worker applies it ------------------------------------


def test_other_clip_passes_when_fire_is_below_its_min_score():
    # The package returned fire at 0.4476 on other.mp4; the registry min_score for fire is 0.60.
    body, kept = check_events.check_answer(answer(("fire", 0.4476, 15)), CAMERA_ID, FRAMES, "other")
    assert kept == []
    assert body["detections"][0]["score"] == 0.4476  # the raw detection is kept unfiltered


def test_expected_label_below_its_min_score_fails():
    with pytest.raises(ValueError):
        check_events.check_answer(answer(("fight", 0.50, 19)), CAMERA_ID, FRAMES, "fight")


def test_expected_label_at_its_min_score_passes():
    _, kept = check_events.check_answer(answer(("fall", 0.65, 19)), CAMERA_ID, FRAMES, "fall")
    assert kept == ["fall"]


def test_other_clip_fails_when_a_label_reaches_its_min_score():
    with pytest.raises(ValueError):
        check_events.check_answer(answer(("running", 0.80, 19)), CAMERA_ID, FRAMES, "other")


def test_a_detection_outside_the_window_is_rejected():
    with pytest.raises(ValueError):
        check_events.validate_answer(answer(("fight", 0.9, 99)), CAMERA_ID, FRAMES)


def test_events_record_is_the_detection_list_and_the_exact_registry_entry():
    body = answer(("fire", 0.9, 12)).model_dump(mode="json")
    assert check_events.build_record(body, "fire") == {
        "detection_list": body,
        "registry_entry": {"name": "fire", "min_score": 0.60, "min_duration_ms": 1000, "cooldown_s": 300},
    }
    assert check_events.build_record({"detections": []}, "other") == {"detection_list": {"detections": []}}


def test_crop_is_parsed_as_x_y_width_height():
    assert check_events.parse_crop("0,845,1164,870") == (0, 845, 1164, 870)


@pytest.mark.parametrize("text", ["0,845,1164", "a,b,c,d", "-1,0,10,10", "0,0,0,10"])
def test_a_bad_crop_is_refused(text):
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        check_events.parse_crop(text)


# ---- index and search: record shapes and pass rules -------------------------------------------


def good_facts(**changes):
    facts = {
        "index_status": "completed",
        "index_fields_ok": True,
        "frames_with_boxes": 40,
        "corrupt_status": "failed",
        "corrupt_error": "CORRUPT_FRAME",
        "detection_version": "1.0.0",
        "reid_version": "1.0.0",
        "reid_loaded": True,
        "reid_calls": 30,
        "reid_crops": 60,
        "control_hits": 3,
        "hit_fields_ok": True,
        "embedding_space": "space-a",
        "stored_space": "space-a",
        "mismatch_hits": [],
        "captioning_version": "rev",
        "caption_calls": 3,
        "tags": {"moments": 3, "all_lists": True, "with_tags": 2, "distinct_tags": ["a bicycle"]},
        "tags_leaked": False,
    }
    facts.update(changes)
    return facts


def test_index_records_have_the_guide_shapes():
    records = check_index_models.build_records(good_facts())
    assert records == {
        "scrum-39-person-detection": {"package": "index", "model": "person_detection", "version": "1.0.0", "passed": True},
        "scrum-47-reid": {"package": "index+search", "model": "reid", "version": "1.0.0", "passed": True},
        "scrum-48-video-embedding": {"package": "index", "embedding_space": "space-a", "passed": True},
        "scrum-50-captioning": {"package": "index", "model": "captioning", "version": "rev", "passed": True},
    }


@pytest.mark.parametrize(("change", "ticket"), [
    ({"frames_with_boxes": 0}, "scrum-39-person-detection"),
    ({"corrupt_status": "completed", "corrupt_error": None}, "scrum-39-person-detection"),
    ({"corrupt_error": "PIPELINE_UNAVAILABLE"}, "scrum-39-person-detection"),
    ({"reid_loaded": False, "reid_calls": 0, "reid_crops": 0}, "scrum-47-reid"),
    ({"reid_crops": 0}, "scrum-47-reid"),
    ({"hit_fields_ok": False}, "scrum-47-reid"),
    ({"stored_space": "space-b"}, "scrum-48-video-embedding"),
    ({"mismatch_hits": [{"video_id": "x"}]}, "scrum-48-video-embedding"),
    ({"mismatch_hits": None}, "scrum-48-video-embedding"),
    ({"tags": {"moments": 3, "all_lists": True, "with_tags": 0, "distinct_tags": []}}, "scrum-50-captioning"),
    ({"caption_calls": 0}, "scrum-50-captioning"),
    ({"tags_leaked": True}, "scrum-50-captioning"),
])
def test_each_missing_proof_fails_its_ticket(change, ticket):
    assert check_index_models.build_records(good_facts(**change))[ticket]["passed"] is False


def test_video_decode_failed_also_counts_as_a_typed_bad_frame_error():
    records = check_index_models.build_records(good_facts(corrupt_error="VIDEO_DECODE_FAILED"))
    assert records["scrum-39-person-detection"]["passed"] is True


def test_tag_report_reads_the_package_store(tmp_path):
    db = tmp_path / "index.sqlite3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE moments (video_id TEXT, tags TEXT)")
    con.executemany("INSERT INTO moments VALUES (?, ?)", [
        ("v", json.dumps(["a bicycle", "a hat"])), ("v", json.dumps([])), ("w", json.dumps(["a car"])),
    ])
    con.commit()
    con.close()

    assert check_index_models.tag_report(db, "v") == {
        "moments": 2, "all_lists": True, "with_tags": 1, "distinct_tags": ["a bicycle", "a hat"],
    }


def test_count_boxes_ignores_boxes_too_small_to_crop():
    tracked = [([0, 40], [[("t1", (0.1, 0.1, 0.5, 0.9))], [("t1", (0.5, 0.5, 0.501, 0.501))]])]
    assert check_index_models.count_boxes(tracked, 640, 480, 2) == (1, 1)
    assert check_index_models.count_boxes([], 640, 480, 2) == (0, 0)


def test_find_reid_embedders_picks_the_reid_network_from_the_cache():
    class ReIDEmbedder:
        n_calls = 2
        n_crops = 5

    reid = ReIDEmbedder()
    assert check_index_models.find_reid_embedders({"detector": object(), "reid": reid}) == [reid]


def test_a_damaged_first_frame_fails_with_a_typed_decode_error(tmp_path, monkeypatch):
    pytest.importorskip("av")
    from ai.packages.vendor.nlp import video
    from ai.packages.vendor.nlp.errors import IndexFailure

    def decoded_past_the_damage(*args):
        raise AssertionError("the damaged frame was decoded and embedded")

    monkeypatch.setattr(video, "_REGION_FACTORY", None)
    monkeypatch.setattr(video, "_moments", decoded_past_the_damage)
    clip = tmp_path / "corrupt.avi"
    check_index_models.write_corrupt_clip(clip)

    with pytest.raises(IndexFailure) as error:
        video.build(clip)
    assert error.value.code in check_index_models.DECODE_ERRORS
