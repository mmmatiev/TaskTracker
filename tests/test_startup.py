"""Regression cases for the host port becoming available after Compose reports healthy."""

import errno
import ssl
import unittest
from unittest.mock import patch

import smoke


class StartupTests(unittest.TestCase):
    def test_reset_after_recreate(self):
        with (
            patch.object(
                smoke,
                "request",
                side_effect=[ConnectionResetError(errno.ECONNRESET, "reset"), b"web"],
            ) as get,
            patch.object(smoke.time, "sleep"),
        ):
            self.assertEqual(smoke.home_page(), "web")
            self.assertEqual(get.call_count, 2)

    def test_certificate_or_http_failure_is_final(self):
        for error in (ssl.SSLCertVerificationError(), RuntimeError("HTTP 500")):
            with patch.object(smoke, "request", side_effect=error) as get:
                with self.assertRaises(type(error)):
                    smoke.home_page()
                get.assert_called_once()

    def test_timeout_is_final(self):
        with (
            patch.object(smoke.time, "monotonic", side_effect=[0, 16]),
            patch.object(smoke, "request", side_effect=TimeoutError()),
        ):
            with self.assertRaises(TimeoutError):
                smoke.home_page()
