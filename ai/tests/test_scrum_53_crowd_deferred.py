"""SCRUM-53: crowd_formation is deferred to Phase 2 (no model), by team decision.

The label stays registered with its defaults, the events package never returns it, and nothing
fails or logs an error because it has no model.
"""

import json
import logging
import sys

import pytest

from ai.contracts.packages import LiveLabel
from ai.registry import loader

from conftest import AI_DIR

CROWD = {"name": "crowd_formation", "min_score": 0.60, "min_duration_ms": 3000, "cooldown_s": 120}
EVENTS_CONFIG = AI_DIR / "packages" / "vendor" / "events" / "config.json"


def test_crowd_formation_stays_registered_with_its_defaults():
    assert LiveLabel("crowd_formation") is LiveLabel.CROWD_FORMATION
    assert loader.get_label("crowd_formation").model_dump() == CROWD
    assert CROWD in [label.model_dump() for label in loader.get_live_labels().data.labels]


def test_the_events_package_has_no_crowd_output():
    # The package's labels are its action head (event_labels) plus fire; crowd_formation is not one.
    config = json.loads(EVENTS_CONFIG.read_text(encoding="utf-8"))
    assert "crowd_formation" not in config["event_labels"]


def test_the_events_package_declares_crowd_formation_unsupported():
    pytest.importorskip("torch")
    from ai.packages.vendor import events

    assert events.UNSUPPORTED_LABELS == ("crowd_formation",)
    assert "crowd_formation" not in events.SUPPORTED_LABELS


def test_loading_and_serving_the_labels_logs_no_warning_or_error(caplog):
    loader.load_registry.cache_clear()
    with caplog.at_level(logging.DEBUG):
        loader.load_registry()
        loader.get_live_labels()
        loader.get_vocabulary()
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_check_events_refuses_a_crowd_run_with_a_clear_message(monkeypatch, capsys):
    pytest.importorskip("torch")
    from ai.contracts import check_events

    monkeypatch.setenv("PACKAGE_MODE", "real")
    monkeypatch.setattr(sys, "argv", ["check_events", "unused.mp4", "--expect", "crowd_formation"])
    with pytest.raises(SystemExit) as stop:
        check_events.main()
    assert stop.value.code == 2  # argparse usage error, before any clip is read
    assert "registered but has no model in this release" in capsys.readouterr().err
