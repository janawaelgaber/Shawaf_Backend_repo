import unittest

import yaml

from scripts.build_frontend_swagger import SOURCE, frontend, operations


class FrontendSpecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = yaml.safe_load(SOURCE.read_text(encoding="utf8"))
        cls.doc = frontend(cls.source)

    def test_phase_one_only(self):
        expected = {(p, m) for p, m, o in operations(self.source) if o.get("x-phase") == 1}
        self.assertEqual({(p, m) for p, m, _ in operations(self.doc)}, expected)
        self.assertFalse(any(p.startswith("/internal") for p, _ in expected))

    def test_browser_session(self):
        self.assertEqual(self.doc["security"], [{"bearerAuth": []}])
        for path in ("/auth/refresh", "/auth/logout"):
            self.assertEqual(self.doc["paths"][path]["post"]["security"], [{"refreshCookie": []}])
        self.assertEqual(self.doc["paths"]["/auth/login"]["post"]["security"], [])
        self.assertIn("401", self.doc["paths"]["/auth/invitations/accept"]["post"]["responses"])

    def test_media_and_search_examples(self):
        specs = self.doc["components"]["schemas"]
        self.assertIn("file", specs["CreateUploadRequest"]["required"])
        self.assertIn("clip_job_id", specs["ClipQueued"]["required"])
        self.assertNotIn("include_tentative", specs["SearchRequest"]["properties"])
        body = self.doc["paths"]["/search"]["post"]["requestBody"]["content"]["application/json"]
        self.assertIsNone(body["example"]["identity_reference"])
        self.assertIn("202", self.doc["paths"]["/search-results/{resultId}/clip"]["post"]["responses"])
