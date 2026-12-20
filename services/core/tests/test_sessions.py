import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request
from pydantic import ValidationError

from axis_core.owner import password_hash, password_matches
from axis_core.sessions import Login, PasswordChange, csrf, digest, check_origin


class SessionSecurityTests(unittest.TestCase):
    def test_password_hash_is_salted_and_checks_password(self):
        a = password_hash("example-correct-password")
        b = password_hash("example-correct-password")
        self.assertNotEqual(a, b)
        self.assertTrue(password_matches("example-correct-password", a))
        self.assertFalse(password_matches("example-wrong-password", a))
        self.assertFalse(password_matches("example-correct-password", "broken"))

    def test_csrf_is_stable_and_bound_to_cookie(self):
        self.assertEqual(csrf("session-one"), csrf("session-one"))
        self.assertNotEqual(digest(csrf("session-one")), digest(csrf("session-two")))

    def test_origin_requires_exact_match(self):
        def request(origin):
            return Request({"type": "http", "method": "POST", "headers": [(b"origin", origin)]})

        with patch.dict(os.environ, {"AXIS_ORIGIN": "https://localhost"}):
            check_origin(request(b"https://localhost"))
            with self.assertRaises(HTTPException):
                check_origin(request(b"https://localhost.attacker.example"))

    def test_request_models_reject_unknown_fields(self):
        with self.assertRaises(ValidationError):
            Login(login="owner", password="password", role="owner")
        with self.assertRaises(ValidationError):
            PasswordChange(current_password="old", new_password="new-password-123", role="owner")

    def test_password_rejects_nul(self):
        with self.assertRaises(ValueError):
            password_hash("example-\x00-password")
