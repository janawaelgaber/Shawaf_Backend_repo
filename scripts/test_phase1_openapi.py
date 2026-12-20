"""Validate the Phase 1 OpenAPI contracts and important wire examples.

Run from repository root after installing PyYAML, jsonschema,
openapi-spec-validator, and openapi-schema-validator.
"""
import json
import unittest
from pathlib import Path

import yaml
from openapi_schema_validator import OAS30Validator
from openapi_spec_validator import validate

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
UUID = "11111111-1111-4111-8111-111111111111"
OTHER_UUID = "22222222-2222-4222-8222-222222222222"
TIMESTAMP = "2026-11-03T10:00:00Z"


def read(name):
    return yaml.safe_load((CONTRACTS / name).read_text())


def validates_schema(doc, schema, instance):
    return not list(OAS30Validator({**schema, "components": doc["components"]}).iter_errors(instance))


def validates(doc, name, instance):
    return validates_schema(doc, {"$ref": "#/components/schemas/" + name}, instance)


def response_schema(doc, path, method, status="200"):
    response = doc["paths"][path][method]["responses"][status]
    if "$ref" in response:
        response = doc["components"]["responses"][response["$ref"].rsplit("/", 1)[1]]
    return response["content"]["application/json"]["schema"]


def validates_response(doc, path, method, instance, status="200"):
    return validates_schema(doc, response_schema(doc, path, method, status), instance)


class Phase1Contracts(unittest.TestCase):
    public = read("public-api.v1.yaml")
    inference = read("internal-inference-api.v1.yaml")
    callbacks = read("internal-callbacks.v1.yaml")

    def test_specs_are_valid_openapi(self):
        for doc in [self.public, self.inference, self.callbacks]:
            validate(doc)

    def test_public_search_results_and_saved_search(self):
        result = dict(result_id=UUID, video_id=OTHER_UUID, match_start_ms=25000,
                      match_end_ms=30000, playback_start_ms=23000, playback_end_ms=32000, rank=1)
        schema = json.loads((CONTRACTS / "search.schema.json").read_text())["$defs"]["SearchResult"]
        self.assertEqual(set(result), set(schema["required"]))
        self.assertTrue(validates(self.public, "SearchResult", result))
        self.assertFalse(validates(self.public, "SearchResult", {**result, "score": .78}))
        self.assertFalse(validates(self.public, "SearchResult", {**result, "search_id": UUID}))
        self.assertTrue(validates_response(self.public, "/search", "post", {"data": {"search_id": UUID, "results": [result]}}))
        self.assertTrue(validates_response(self.public, "/search/{searchId}", "get", {"data": {"search_id": UUID, "query_text": "person", "results": []}}))
        self.assertTrue(validates_response(self.public, "/search", "get", {"data": {"items": [{"search_id": UUID, "query_text": "person", "created_at": TIMESTAMP}]}}))

    def test_one_alert_and_separate_decisions(self):
        alert = {"alert_id": UUID, "camera_id": UUID, "organization_id": UUID, "label": "fight",
                 "external_event_id": "evt-123", "opened_at": TIMESTAMP, "status": "new"}
        self.assertTrue(validates_response(self.public, "/alerts", "get", {"data": {"items": [alert]}}))
        self.assertFalse(validates(self.public, "NewAlert", {**alert, "score": .8}))
        ack = {"data": {"alert_id": UUID, "status": "acknowledged", "status_note": None, "acknowledged_at": TIMESTAMP}}
        resolve = {"data": {"alert_id": UUID, "status": "resolved", "status_note": None, "resolved_at": TIMESTAMP}}
        self.assertTrue(validates(self.public, "AcknowledgeAlertEnvelope", ack))
        self.assertTrue(validates(self.public, "ResolveAlertEnvelope", resolve))
        self.assertFalse(validates(self.public, "AcknowledgeAlertEnvelope", resolve))
        self.assertFalse(validates(self.public, "ResolveAlertEnvelope", ack))

    def test_phase2_contracts_only(self):
        self.assertEqual(self.public["components"]["schemas"]["CreateCaseExportRequest"]["properties"]["format"]["enum"], ["pdf", "json_manifest", "media_bundle"])
        self.assertTrue(self.public["paths"]["/cases"]["post"]["description"].startswith("Phase 2."))
        self.assertTrue(self.public["paths"]["/webhook-subscriptions"]["post"]["description"].startswith("Phase 2."))
        self.assertNotIn("signing_secret", self.public["components"]["schemas"]["WebhookSubscription"]["properties"])

    def test_processing_job_acceptance(self):
        job = {"job_id": UUID, "organization_id": UUID, "video_id": OTHER_UUID, "camera_id": UUID,
               "media_ref": "videos/test.mp4", "content_type": "video/mp4", "size_bytes": 1024,
               "recorded_start_utc": None, "pipeline_version": "v1", "attempt": 1, "requested_at": TIMESTAMP}
        self.assertTrue(validates(self.inference, "ProcessingJobRequest", job))
        self.assertFalse(validates(self.inference, "ProcessingJobRequest", {**job, "query_text": "person"}))
        self.assertFalse(validates(self.inference, "ProcessingJobRequest", {k: v for k, v in job.items() if k != "recorded_start_utc"}))
        responses = self.inference["paths"]["/internal/v1/processing-jobs"]["post"]["responses"]
        self.assertEqual(responses["200"]["content"], responses["202"]["content"])
        self.assertIn("409", responses)
        self.assertNotIn("processing_run_id", self.inference["components"]["schemas"]["ClipJobRequest"]["properties"])

    def test_live_stream_and_label_defaults(self):
        stream = {"camera_id": UUID, "mode": "rtsp_pull", "rtsp_url": "rtsp://camera/stream",
                  "config_version": 3, "monitoring": "on",
                  "rules": [{"label": "fight", "min_score": .7, "min_duration_ms": 1000, "cooldown_s": 60}]}
        self.assertTrue(validates(self.inference, "LiveStreamPutRequest", {"organization_id": UUID, "stream": stream}))
        self.assertFalse(validates(self.inference, "LiveStream", {**stream, "monitoring": True}))
        got = self.inference["paths"]["/internal/v1/live-events/labels"]["get"]["responses"]["200"]["content"]["application/json"]["example"]["data"]["labels"]
        expected = json.loads((ROOT / "ai/contracts/fixtures/examples/live_event_labels.json").read_text())
        self.assertEqual(got, expected.get("labels", expected.get("data", {}).get("labels")) if isinstance(expected, dict) else expected)
        self.assertEqual(set(self.inference["components"]["schemas"]["ReadyEnvelope"]["properties"]["data"]["required"]), {"postgres", "redis", "bucket"})
        for key in ("input_schema", "output_schema"):
            self.assertEqual(self.inference["components"]["schemas"]["ModelManifest"]["properties"][key]["type"], "string")

    def test_callbacks_and_duplicate_receipt(self):
        phase1 = {p: v["post"] for p, v in self.callbacks["paths"].items() if v["post"]["x-phase"] == 1}
        self.assertEqual(len(phase1), 5)
        self.assertEqual(set(phase1), {
            "/processing-jobs/{jobId}/progress",
            "/processing-jobs/{jobId}/completed",
            "/processing-jobs/{jobId}/failed",
            "/clip-jobs/{clipJobId}/status", "/live-events",
        })
        self.assertEqual(set(self.callbacks["paths"]) - set(phase1), {"/live-events/{externalEventId}/updates"})
        self.assertTrue(self.callbacks["servers"][0]["url"].endswith("/internal/v1"))
        self.assertIn("hmac", self.callbacks["security"][0])
        for path in self.callbacks["paths"]:
            ref = response_schema(self.callbacks, path, "post")["$ref"]
            self.assertEqual(ref, "#/components/schemas/AckEnvelope")
        base = {"job_id": UUID, "sequence": 1, "sent_at": TIMESTAMP}
        self.assertTrue(validates(self.callbacks, "ProgressCallback", {**base, "stage": "probe"}))
        self.assertTrue(validates(self.callbacks, "FailedCallback", {**base, "failed_stage": "index", "error": "test"}))
        self.assertFalse(validates(self.callbacks, "FailedCallback", {**base, "failed_stage": "upload", "error": "test"}))
        self.assertTrue(validates(self.callbacks, "CompletedCallback", {**base, "media_info": {"duration_ms": 60000, "width": 1920, "height": 1080, "fps": 30, "codec": "h264"}}))
        self.assertTrue(validates(self.callbacks, "ClipStatusCallback", {"clip_job_id": UUID, "sequence": 1, "state": "failed", "clip_ref": None}))
        self.assertFalse(validates(self.callbacks, "ClipStatusCallback", {"clip_job_id": UUID, "sequence": 1, "state": "failed"}))
        self.assertTrue(validates(self.callbacks, "LiveEventCallback", {"camera_id": UUID, "organization_id": UUID, "label": "fight", "score": .8, "external_event_id": "evt-123", "sequence": 1, "sent_at": TIMESTAMP}))
        self.assertTrue(validates(self.callbacks, "LiveEventUpdateCallback", {"external_event_id": "evt-123", "sequence": 2, "sent_at": TIMESTAMP, "snapshot_ref": "snapshot.jpg", "clip_ref": "clip.mp4"}))
        for duplicate in [True, False]:
            self.assertTrue(validates(self.callbacks, "AckEnvelope", {"data": {"accepted": True, "duplicate": duplicate}}))
        self.assertFalse(validates(self.callbacks, "AckEnvelope", {"data": {"accepted": True}}))
        self.assertFalse(validates(self.callbacks, "AckEnvelope", {"data": {"accepted": True, "duplicate": False, "id": UUID}}))

    def test_public_required_envelopes_and_clip_shapes(self):
        for path, method in [("/search", "post"), ("/search", "get"), ("/search/{searchId}", "get"), ("/alerts", "get")]:
            self.assertFalse(validates_response(self.public, path, method, {}))
            self.assertIn("401", self.public["paths"][path][method]["responses"])
        clip_path = "/search-results/{resultId}/clip"
        signed = {"data": {"url": "https://example.org/signed", "expires_at": TIMESTAMP}}
        queued = {"data": {"clip_job_id": UUID, "state": "queued"}}
        self.assertTrue(validates_response(self.public, clip_path, "post", signed))
        self.assertTrue(validates_response(self.public, clip_path, "post", queued, "202"))
        self.assertTrue(validates_response(self.public, clip_path, "get", signed))
        self.assertTrue(validates_response(self.public, clip_path, "get", queued))
        self.assertTrue(validates(self.public, "SearchRequest", {"query_text": "person", "identity_reference": None}))
        self.assertFalse(validates(self.public, "SearchRequest", {"query_text": "person"}))

    def test_callback_schema_fields_agree(self):
        for filename in ("callbacks.schema.json", "live-event.schema.json"):
            definitions = json.loads((CONTRACTS / filename).read_text())["$defs"]
            for name, schema in definitions.items():
                original = self.callbacks["components"]["schemas"][name]
                self.assertEqual(set(original.get("required", [])), set(schema.get("required", [])))
                self.assertEqual(set(original.get("properties", {})), set(schema.get("properties", {})))
                self.assertEqual(original.get("enum"), schema.get("enum"))


if __name__ == "__main__":
    unittest.main()
