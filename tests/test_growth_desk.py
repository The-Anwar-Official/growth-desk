import datetime as dt
from tests.conftest import register

TODAY = dt.date.today()


def make_lead(client, auth, **kw):
    body = {"name": "Sharma Sweets", "contact_person": "Ramesh", "phone": "9876543210",
            "email": "ramesh@sharma.example", "source": "referral",
            "services": ["Web Development", "SEO"], "status": "Replied",
            "follow_up_date": (TODAY + dt.timedelta(days=2)).isoformat(),
            "next_step": "Send portfolio"}
    body.update(kw)
    return client.post("/api/leads", json=body, headers=auth)


def test_health_and_protected(client):
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/api/leads").status_code == 401
    assert client.get("/api/dashboard").status_code == 401


def test_auth_flow(client):
    h = register(client, "flow@example.com")
    assert client.get("/api/me").json()["business"]["name"] == "Amit Digital"
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/me").status_code == 401
    r = client.post("/api/auth/login", json={"email": "flow@example.com", "password": "wrong-pass"})
    assert r.status_code == 401
    r = client.post("/api/auth/login", json={"email": "flow@example.com", "password": "password123"})
    assert r.status_code == 200


def test_csrf_required(client, auth):
    r = client.post("/api/leads", json={"name": "No CSRF"})
    assert r.status_code == 403


def test_lead_crud_search_filter_pagination(client, auth):
    r = make_lead(client, auth)
    assert r.status_code == 201, r.text
    lead = r.json()
    make_lead(client, auth, name="Jaipur Jewels", phone="9000000001",
              email="j@jewels.example", source="instagram", status="New",
              services=["Social Media"])
    make_lead(client, auth, name="City Clinic", phone="9000000002",
              email="c@clinic.example", source="website_form", status="Qualified",
              services=["Google Business Profile"])
    d = client.get("/api/leads", params={"q": "sharma"}).json()
    assert d["total"] == 1 and d["items"][0]["name"] == "Sharma Sweets"
    assert client.get("/api/leads", params={"status": "New"}).json()["total"] == 1
    assert client.get("/api/leads", params={"source": "instagram"}).json()["total"] == 1
    assert client.get("/api/leads", params={"service": "SEO"}).json()["total"] == 1
    page = client.get("/api/leads", params={"page": 2, "page_size": 2}).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    # update + archive
    body = {k: lead[k] for k in ("name", "contact_person", "phone", "email", "source",
            "services", "notes", "next_step")}
    body.update(status="Call Booked", follow_up_date=None, last_interaction_date=None)
    r = client.patch(f"/api/leads/{lead['id']}", json=body, headers=auth)
    assert r.json()["status"] == "Call Booked"
    assert client.delete(f"/api/leads/{lead['id']}", headers=auth).json()["archived"] is True
    assert client.get("/api/leads").json()["total"] == 2


def test_validation(client, auth):
    assert make_lead(client, auth, source="mars").status_code == 422
    assert make_lead(client, auth, status="Sleeping").status_code == 422
    assert make_lead(client, auth, services=["Magic"]).status_code == 422
    assert make_lead(client, auth, email="not-an-email").status_code == 422


def test_duplicate_warning(client, auth):
    assert make_lead(client, auth).status_code == 201
    r = make_lead(client, auth, name="Same Phone Shop")
    assert r.status_code == 409 and r.json()["error"]["code"] == "possible_duplicate"
    r = make_lead(client, auth, name="Same Phone Shop", confirm_duplicate=True)
    assert r.status_code == 201


def test_overdue_and_dashboard(client, auth):
    make_lead(client, auth, follow_up_date=(TODAY - dt.timedelta(days=3)).isoformat())
    make_lead(client, auth, name="Due Today Co", phone="9000000010", email="d@d.example",
              follow_up_date=TODAY.isoformat(), status="Qualified")
    make_lead(client, auth, name="Done Co", phone="9000000011", email="e@e.example",
              follow_up_date=(TODAY - dt.timedelta(days=5)).isoformat(), status="Customer")
    d = client.get("/api/dashboard").json()
    assert d["total_leads"] == 3 and d["overdue_follow_ups"] == 1
    assert d["follow_ups_due_today"] == 1 and d["qualified"] == 1 and d["customers"] == 1
    over = client.get("/api/leads", params={"overdue": "true"}).json()
    assert over["total"] == 1 and over["items"][0]["overdue"] is True


def test_activity_log(client, auth):
    lead = make_lead(client, auth).json()
    r = client.post(f"/api/leads/{lead['id']}/activity",
                    json={"note": "Called, asked for portfolio"}, headers=auth)
    assert r.status_code == 201
    assert r.json()["activities"][0]["note"].startswith("Called")
    assert r.json()["last_interaction_date"] == TODAY.isoformat()


def test_scoring_reasons(client, auth):
    hot = make_lead(client, auth).json()  # referral, 2 services, Replied, full contact, due soon
    assert hot["score"]["score"] >= 70 and hot["score"]["band"] == "Hot"
    assert any("Service fit" in r for r in hot["score"]["reasons"])
    assert any("Source quality" in r for r in hot["score"]["reasons"])
    cold = make_lead(client, auth, name="Cold Co", phone="", email="", contact_person="",
                     source="cold_outreach", services=[], status="New",
                     follow_up_date=None).json()
    assert cold["score"]["score"] < 20 and cold["score"]["band"] == "Cold"
    assert cold["score"]["reasons"]  # reasons always present


def test_drafts_english_hindi_and_history(client, auth):
    lead = make_lead(client, auth).json()
    r = client.post(f"/api/leads/{lead['id']}/drafts",
                    json={"kind": "first_contact", "language": "english", "tone": "friendly"},
                    headers=auth)
    assert r.status_code == 201, r.text
    body = r.json()["body"]
    assert "Sharma Sweets" in body and "Web Development" in body and "stop" in body
    r2 = client.post(f"/api/leads/{lead['id']}/drafts",
                     json={"kind": "follow_up", "language": "hindi", "tone": "formal"},
                     headers=auth)
    assert "Namaste" in r2.json()["body"] and "stop" in r2.json()["body"]
    detail = client.get(f"/api/leads/{lead['id']}").json()
    assert len(detail["drafts"]) == 2
    # edit a draft
    did = detail["drafts"][0]["id"]
    r3 = client.patch(f"/api/leads/{lead['id']}/drafts/{did}",
                      json={"body": "Edited draft"}, headers=auth)
    assert r3.json()["body"] == "Edited draft"
    assert client.post(f"/api/leads/{lead['id']}/drafts",
                       json={"kind": "spam_blast"}, headers=auth).status_code == 422


def test_tenant_isolation(client, auth):
    lead = make_lead(client, auth).json()
    client.post(f"/api/leads/{lead['id']}/drafts", json={}, headers=auth)
    other = register(client, "other@example.com", business="Other Agency")
    assert client.get("/api/leads").json()["total"] == 0
    assert client.get(f"/api/leads/{lead['id']}").status_code == 404
    assert client.post(f"/api/leads/{lead['id']}/activity",
                       json={"note": "x"}, headers=other).status_code == 404
    assert client.post(f"/api/leads/{lead['id']}/drafts",
                       json={}, headers=other).status_code == 404
    assert client.delete(f"/api/leads/{lead['id']}", headers=other).status_code == 404
    assert client.get("/api/dashboard").json()["total_leads"] == 0
