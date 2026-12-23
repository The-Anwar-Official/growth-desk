"""Optional Gemini integration — FREE TIER ONLY.

Hard rule from the owner: not one rupee may be spent. Billing must NOT be
enabled on the Google account. This module only calls Gemini when a key is
present in the GEMINI_API_KEY environment variable, makes exactly ONE
attempt per request (never a retry loop), and returns None on any error,
quota exhaustion, or missing key so callers fall back to templates / the
keyword knowledge base. The app keeps working fully without AI.

The key is read from the environment only. It is never stored in the
database, never sent to the frontend, and never logged.
"""
import json
import os
import urllib.error
import urllib.request

API_HOST = "generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-3.8-flash"
MAX_DAILY_LIMIT = 50  # conservative free-tier guard; can only be lowered


def api_key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def configured():
    return bool(api_key())


def model_name():
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL


def env_daily_cap():
    """Server-wide cap from env, clamped to [0, MAX_DAILY_LIMIT]."""
    try:
        value = int(os.environ.get("GEMINI_DAILY_LIMIT", MAX_DAILY_LIMIT))
    except (TypeError, ValueError):
        value = MAX_DAILY_LIMIT
    return max(0, min(value, MAX_DAILY_LIMIT))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused")


def _post_json(url, payload, key):
    """One HTTPS POST. Tests monkeypatch this; no real key in tests."""
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.build_opener(_NoRedirect()).open(request, timeout=20) as resp:
        return json.loads(resp.read().decode() or "{}")


def generate_text(prompt, max_tokens=600):
    """Return Gemini text, or None on missing key / any failure.

    Single attempt only — quota (429) or any error means the caller uses
    its free fallback. No retries, so a dead free quota can never turn
    into repeated calls.
    """
    key = api_key()
    if not key:
        return None
    url = f"https://{API_HOST}/v1beta/models/{model_name()}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.4},
    }
    try:
        data = _post_json(url, payload, key)
        text = data["candidates"][0]["content"]["parts"][0]["text"]
    except Exception:
        return None
    text = (text or "").strip()
    return text or None
