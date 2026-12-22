"""SCRUM-118. Apply each camera's thresholds to consecutive model observations."""

from ai.contracts.packages import Detection


class RuleGate:
    def __init__(self, camera_id, rules):
        self.camera_id = camera_id
        self.rules = {r["label"]: r for r in rules}
        self.since = {}
        self.last_sent = {}

    def interrupted(self):
        self.since.clear()

    def confirmed(self, detections: list[Detection], now: float):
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
        for label, detection in strongest.items():
            rule = self.rules[label]
            start = self.since.setdefault(label, now)
            if now - start < rule["min_duration_ms"] / 1000:
                continue
            if now - self.last_sent.get(label, float("-inf")) < rule["cooldown_s"]:
                continue
            yield detection
