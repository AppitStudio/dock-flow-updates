import io
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from sync_keyper_releases import MAX_ATTEMPTS, Release, register_release


class Response(io.BytesIO):
    status = 200


class StableRegistrationTest(unittest.TestCase):
    @patch("sync_keyper_releases.urllib.request.urlopen")
    def test_appcast_registration_explicitly_promotes_stable_release(self, urlopen):
        release = Release(
            "5.0.8", "62", datetime(2026, 10, 20, tzinfo=timezone.utc),
            "https://example.com/v5.0.8/App.dmg",
        )
        urlopen.return_value = Response(json.dumps({
            "product": "extradock", "track": "v5-stable", "version": release.version,
            "download_url": release.download_url, "is_prerelease": False,
        }).encode())

        self.assertEqual(register_release(
            "https://keyper.example/api/releases", "test-token", release,
        ), 200)

        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data), {
            "version": release.version,
            "released_at": release.released_at.isoformat(),
            "download_url": release.download_url,
            "is_prerelease": False,
        })
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")


class RegistrationRetryTest(unittest.TestCase):
    """Keyper outages are retried with backoff instead of failing the release."""

    def setUp(self):
        self.release = Release(
            "5.0.8", "62", datetime(2026, 10, 20, tzinfo=timezone.utc),
            "https://example.com/v5.0.8/App.dmg",
        )

    def ok(self):
        return Response(json.dumps({
            "product": "extradock", "track": "v5-stable", "version": self.release.version,
            "download_url": self.release.download_url, "is_prerelease": False,
        }).encode())

    @staticmethod
    def http_error(code):
        return HTTPError("https://keyper.example/api/releases", code, "Error", {},
                         io.BytesIO(b"Bad Gateway"))

    @patch("sync_keyper_releases.time.sleep")
    @patch("sync_keyper_releases.urllib.request.urlopen")
    def test_outage_then_recovery_registers(self, urlopen, sleep):
        urlopen.side_effect = [self.http_error(502), URLError("timed out"), self.ok()]
        self.assertEqual(register_release(
            "https://keyper.example/api/releases", "test-token", self.release,
        ), 200)
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [10, 20])

    @patch("sync_keyper_releases.time.sleep")
    @patch("sync_keyper_releases.urllib.request.urlopen")
    def test_persistent_outage_fails_after_all_attempts(self, urlopen, sleep):
        urlopen.side_effect = [self.http_error(503) for _ in range(MAX_ATTEMPTS)]
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            register_release("https://keyper.example/api/releases", "test-token", self.release)
        self.assertEqual(urlopen.call_count, MAX_ATTEMPTS)
        self.assertLessEqual(max(c.args[0] for c in sleep.call_args_list), 120)

    @patch("sync_keyper_releases.time.sleep")
    @patch("sync_keyper_releases.urllib.request.urlopen")
    def test_client_error_is_not_retried(self, urlopen, sleep):
        urlopen.side_effect = self.http_error(422)
        with self.assertRaisesRegex(RuntimeError, "HTTP 422"):
            register_release("https://keyper.example/api/releases", "test-token", self.release)
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
