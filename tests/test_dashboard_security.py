"""Security regression tests for the Bosch eBike Flask dashboard."""
from __future__ import annotations

import base64
import unittest
from unittest.mock import MagicMock

import dashboard


class DashboardSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_mqtt = dashboard._mqtt_client
        self._orig_base = dashboard._base_topic
        self.mock_mqtt = MagicMock()
        dashboard._mqtt_client = self.mock_mqtt
        dashboard._base_topic = "bosch_ebike"
        dashboard.configure_security(dashboard.app, username="admin", password="", api_token="")
        self.client = dashboard.app.test_client()

    def tearDown(self) -> None:
        dashboard._mqtt_client = self._orig_mqtt
        dashboard._base_topic = self._orig_base
        dashboard.configure_security(dashboard.app, username="admin", password="", api_token="")

    def test_security_headers_and_no_wildcard_cors(self) -> None:
        for path in ("/", "/api/state"):
            resp = self.client.get(path, headers={"Origin": "https://evil.example"})
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("Access-Control-Allow-Origin", resp.headers)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")

    def test_cross_origin_pair_post_blocked(self) -> None:
        resp = self.client.post(
            "/pair",
            headers={
                "Host": "e-bike-bridge.local:8080",
                "Origin": "https://evil.example",
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.mock_mqtt.publish.assert_not_called()

    def test_null_origin_pair_post_blocked(self) -> None:
        resp = self.client.post(
            "/pair",
            headers={
                "Host": "e-bike-bridge.local:8080",
                "Origin": "null",
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.mock_mqtt.publish.assert_not_called()

    def test_cross_site_sec_fetch_pair_post_blocked(self) -> None:
        resp = self.client.post(
            "/pair",
            headers={
                "Host": "e-bike-bridge.local:8080",
                "Sec-Fetch-Site": "cross-site",
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.mock_mqtt.publish.assert_not_called()

    def test_same_origin_pair_post_allowed(self) -> None:
        resp = self.client.post(
            "/pair",
            headers={
                "Host": "e-bike-bridge.local:8080",
                "Origin": "http://e-bike-bridge.local:8080",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(resp.status_code, 204)
        self.mock_mqtt.publish.assert_called_once_with("bosch_ebike/bridge/pairing/set", "PRESS")

    def test_basic_and_token_auth(self) -> None:
        dashboard.configure_security(
            dashboard.app,
            username="testuser",
            password="strong-password",
            api_token="secret-token-xyz",
        )

        # Unauthenticated requests must return 401
        resp_root = self.client.get("/")
        self.assertEqual(resp_root.status_code, 401)
        self.assertIn("Basic", resp_root.headers.get("WWW-Authenticate", ""))

        resp_pair = self.client.post("/pair")
        self.assertEqual(resp_pair.status_code, 401)
        self.mock_mqtt.publish.assert_not_called()

        # Wrong credentials rejected
        bad_basic = base64.b64encode(b"testuser:wrong").decode("ascii")
        resp_bad = self.client.get("/api/state", headers={"Authorization": f"Basic {bad_basic}"})
        self.assertEqual(resp_bad.status_code, 401)

        # Valid Basic credentials accepted
        good_basic = base64.b64encode(b"testuser:strong-password").decode("ascii")
        resp_ok = self.client.get("/api/state", headers={"Authorization": f"Basic {good_basic}"})
        self.assertEqual(resp_ok.status_code, 200)

        # Valid Bearer token accepted
        resp_bearer = self.client.get(
            "/api/state",
            headers={"Authorization": "Bearer secret-token-xyz"},
        )
        self.assertEqual(resp_bearer.status_code, 200)

        # Valid X-API-Key accepted on POST /pair
        resp_key = self.client.post(
            "/pair",
            headers={"X-API-Key": "secret-token-xyz"},
        )
        self.assertEqual(resp_key.status_code, 204)
        self.mock_mqtt.publish.assert_called_once_with("bosch_ebike/bridge/pairing/set", "PRESS")


if __name__ == "__main__":
    unittest.main()
