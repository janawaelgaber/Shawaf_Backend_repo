"""SCRUM-118. Apply each camera's thresholds to consecutive model observations."""

import logging

from ai.contracts.packages import Detection

logger = logging.getLogger(__name__)


class RuleGate:
    def __init__(self, camera_id, rules):
        self.camera_id = camera_id
        self.rules = {r["label"]: r for r in rules}
        self.since = {}
        self.last_sent = {}

    def interrupted(self):
        self.since.clear()

    def confirmed(self, detections: list[Detection], now: float, *, two_votes=False):
        strongest = {}
        for detection in detections:
            label = detection.label.value
            rule = self.rules.get(label)
            if detection.camera_id != self.camera_id or not rule or detection.score < rule["min_score"]:
                continue
            if label not in strongest or detection.score > strongest[label].score:
                strongest[label] = detection
        for label in self.since.keys() - strongest.keys():
            del self.since[label]
        # Count duration from the first qualifying vote, including for fire.
        # Fresh fire wins only once confirmed. A single flash cannot hide an action.
        previous = set(self.since)
        for label in strongest:
            self.since.setdefault(label, now)
        for label in sorted(strongest, key=lambda name: name != "fire"):
            detection = strongest[label]
            rule = self.rules[label]
            if two_votes and label not in previous:
                continue
            if now - self.since[label] + 1e-6 < rule["min_duration_ms"] / 1000:
                continue
            if now - self.last_sent.get(label, float("-inf")) >= rule["cooldown_s"]:
                yield detection
            else:
                logger.debug("Camera %s cooldown suppressed %s", self.camera_id, label)
            if two_votes:
                return
