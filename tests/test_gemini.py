"""Gemini integration tests — mocked HTTP, no real key, no network.

Free-tier rules under test: AI only when key present + enabled + under the
daily limit; any failure/quota falls back to template/KB; exactly one
attempt per request (no retry loop); key never exposed to the frontend.
"""
import pytest

from app import gemini
from tests.conftest import register

FAKE_KEY = "test-key-not-real"


@pytest.fixture()
def ai_on(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    calls = []

    def fake_post(url, payload, key):
        calls.append({"url": url, "payload": payload, "key": key})
        prompt = payload["contents"][0]["parts"][0]["text"]
        if "HANDOFF" in prompt and "price" not in prompt.lower().split("visitor question:")[-1]:
            text = "HANDOFF"
        elif "approved answers" in prompt.lower():
            text = "Website price starts from the approved rate card."
        else:
            text = "Hi Sharma ji, a short AI-written draft for you."
        return {"candidates": [{"content": {"parts": [{"text": text}]}}]}

    monkeypatch.setattr(gemini, "_post_json", fake_post)
    return calls


def make_lead(client, headers, name="Sharma Tailors"):
    r = client.post("/api/leads", headers=headers, json={
        "name": name, "contact_person": "Sharma", "phone": "9876543210",
        "source": "instagram", "services": ["Web Development"]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_no_key_falls_back_to_template(client, auth, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    lead_id = make_lead(client, auth)
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    assert r.status_code == 201
    assert r.json()["source"] == "template"
    assert "stop" in r.json()["body"].lower()
    s = client.get("/api/ai/settings", headers=auth).json()
    assert s["configured"] is False and s["free_only"] is True
    assert FAKE_KEY not in str(s)


def test_gemini_draft_success_and_counter(client, auth, ai_on):
    lead_id = make_lead(client, auth)
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source"] == "gemini"
    assert "AI-written draft" in body["body"]
    assert "stop" in body["body"].lower()  # opt-out appended
    assert len(ai_on) == 1  # exactly one attempt
    assert ai_on[0]["key"] == FAKE_KEY
    assert "generativelanguage.googleapis.com" in ai_on[0]["url"]
    s = client.get("/api/ai/settings", headers=auth).json()
    assert s["configured"] is True and s["used_today"] == 1
    assert s["daily_limit"] == 50 and FAKE_KEY not in str(s)


def test_api_failure_falls_back_no_retry(client, auth, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    calls = []

    def boom(url, payload, key):
        calls.append(1)
        raise RuntimeError("429 quota exhausted")

    monkeypatch.setattr(gemini, "_post_json", boom)
    lead_id = make_lead(client, auth)
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    assert r.status_code == 201
    assert r.json()["source"] == "template"
    assert len(calls) == 1  # no retry loop on quota/error


def test_toggle_off_and_daily_limit(client, auth, ai_on):
    lead_id = make_lead(client, auth)
    r = client.patch("/api/ai/settings", headers=auth,
                     json={"ai_enabled": False, "ai_daily_limit": 50})
    assert r.json()["enabled"] is False
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    assert r.json()["source"] == "template" and len(ai_on) == 0

    client.patch("/api/ai/settings", headers=auth,
                 json={"ai_enabled": True, "ai_daily_limit": 1})
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    assert r.json()["source"] == "gemini"
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    assert r.json()["source"] == "template"  # limit reached -> free fallback
    assert len(ai_on) == 1


def test_limit_cannot_exceed_50(client, auth):
    r = client.patch("/api/ai/settings", headers=auth,
                     json={"ai_enabled": True, "ai_daily_limit": 500})
    assert r.status_code == 422


def test_assistant_ai_grounded_and_handoff(client, auth, ai_on):
    client.post("/api/kb", headers=auth, json={
        "topic": "Website price", "question": "Website ka price kya hai?",
        "answer": "Website price starts from the approved rate card.",
        "keywords": "website, price"})
    r = client.post("/api/assistant/chat", headers=auth,
                    json={"message": "website price batao"})
    assert r.status_code == 200, r.text
    assert r.json()["handoff"] is False and r.json()["ai_used"] is True
    assert "approved rate card" in r.json()["answer"]
    # Unknown topic: model says HANDOFF, keyword match also fails -> handoff.
    r = client.post("/api/assistant/chat", headers=auth,
                    json={"message": "Do you sell shoes in Delhi?"})
    assert r.json()["handoff"] is True and r.json()["ai_used"] is False


def test_assistant_keyword_fallback_without_ai(client, auth, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    client.post("/api/kb", headers=auth, json={
        "topic": "Website price", "question": "Website ka price kya hai?",
        "answer": "Approved price answer.", "keywords": "website, price"})
    r = client.post("/api/assistant/chat", headers=auth,
                    json={"message": "website price?"})
    assert r.json()["answer"] == "Approved price answer."
    assert r.json()["ai_used"] is False


def test_ai_usage_tenant_isolation(client, auth, ai_on):
    lead_id = make_lead(client, auth)
    client.post(f"/api/leads/{lead_id}/drafts", headers=auth, json={})
    other = register(client, "other-biz@example.com", business="Other Biz")
    s = client.get("/api/ai/settings", headers=other).json()
    assert s["used_today"] == 0  # other business has its own counter
    # Other business cannot draft for this lead.
    r = client.post(f"/api/leads/{lead_id}/drafts", headers=other, json={})
    assert r.status_code == 404
