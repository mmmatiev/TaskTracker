"""Общая фильтрация учебных журналов. Секреты заменяются до доставки."""

import re
from pathlib import Path


def _key_file(path=None):
    if path:
        return Path(path)
    here = Path(__file__).resolve().parent
    for candidate in (
        here / "keys.txt",
        here.parent / "fluent-bit" / "keys.txt",
        Path("/opt/axis/keys.txt"),
    ):
        if candidate.is_file():
            return candidate
    return None


def load_keys(path=None):
    candidate = _key_file(path)
    if candidate is None:
        return (
            "password",
            "passwd",
            "secret",
            "token",
            "authorization",
            "cookie",
            "api_key",
            "private_key",
            "credential",
            "csrf",
            "session",
            "bearer",
        )
    keys = []
    for line in candidate.read_text(encoding="utf-8").splitlines():
        item = line.strip().lower()
        if item and not item.startswith("#"):
            keys.append(item)
    return tuple(keys)


def _patterns(keys):
    # Mask the credential before a neighbouring field can consume the scheme.
    compiled = [(re.compile(r"Bearer\s+[^\s\",}]+", re.IGNORECASE), "Bearer [filtered]")]
    for key in keys:
        quoted = re.escape(key)
        compiled.append(
            (
                re.compile(rf'("{quoted}"\s*:\s*")(?:[^"\\]|\\.)*"', re.IGNORECASE),
                r'\1[filtered]"',
            )
        )
        compiled.append(
            (
                re.compile(rf'({quoted}\s*=\s*)[^\s",}}]+', re.IGNORECASE),
                r"\1[filtered]",
            )
        )
        compiled.append(
            (
                re.compile(rf'({quoted}\s*:\s*)[^\s",}}]+', re.IGNORECASE),
                r"\1[filtered]",
            )
        )
    compiled.append(
        (
            re.compile(
                r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
                re.DOTALL,
            ),
            "[filtered-private-key]",
        )
    )
    return compiled


def scrub(text, keys=None):
    if not isinstance(text, str):
        return text
    updated = text
    for pattern, replacement in _patterns(load_keys() if keys is None else keys):
        updated = pattern.sub(replacement, updated)
    if "PRIVATE KEY" in updated:
        updated = "[filtered-private-key]"
    return updated


def key_forbidden(name, keys):
    lower = name.lower()
    return any(item == lower or item in lower for item in keys)


def scrub_obj(value, keys):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if key_forbidden(str(key), keys):
                cleaned[key] = "[filtered]"
            else:
                cleaned[key] = scrub_obj(item, keys)
        return cleaned
    if isinstance(value, list):
        return [scrub_obj(item, keys) for item in value]
    if isinstance(value, str):
        return scrub(value, keys)
    return value
