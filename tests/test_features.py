import datetime as dt
import itertools
import json

from tests.conftest import register

_n = itertools.count(1000)


def fresh(client):
    return register(client, f"feat{next(_n)}@example.com")


def make_lead(client, h, **kw):
    body = {"name": "Sharma Tailors", "phone": "98765 43210",
            "source": "instagram", "services": ["Web Development"]}
    body.update(kw)
    r = client.post("/api/leads", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_whatsapp_link_format_and_draft(client):
    h = fresh(client)
    lead = make_lead(client, h)
    assert lead["whatsapp_url"] == "https://wa.me/919876543210"
    r = client.post(f"/api/leads/{lead['id']}/drafts",
                    json={"kind": "first_contact"}, headers=h)
    assert r.status_code == 201
    detail = client.get(f"/api/leads/{lead['id']}", headers=h).json()
    assert detail["whatsapp_url"].startswith("https://wa.me/919876543210?text=")
    assert "%20" in detail["whatsapp_url"] or "+" not in detail["whatsapp_url"].split("?text=")[1][:20]
    wa = client.get(f"/api/leads/{lead['id']}/whatsapp", headers=h).json()
    assert wa["whatsapp_url"] == detail["whatsapp_url"]
    no_phone = make_lead(client, h, name="No Phone Co", phone="")
    assert no_phone["whatsapp_url"] is None
    assert client.get(f"/api/leads/{no_phone['id']}/whatsapp", headers=h).status_code == 422
    intl = make_lead(client, h, name="Intl Co", phone="+91 98111 22222")
    assert intl["whatsapp_url"] == "https://wa.me/919811122222"


CSV = ("Business,Contact,Mobile,Email,Source,Services,Notes\n"
       "Cafe Aroma,Priya,9812345678,priya@example.com,referral,Social Media; SEO,Reels\n"
       "Cafe Copy,Priya,9812345678,,referral,SEO,duplicate phone in file\n"
       ",No Name,9999999999,,other,,invalid no name\n"
       "Bad Email Co,X,9777777777,not-an-email,other,,invalid email\n")


def test_csv_import_preview_dup_invalid(client):
    h = fresh(client)
    make_lead(client, h, name="Existing", phone="9000000001")
    r = client.post("/api/leads/import/preview", json={"csv_text": CSV}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["ok"], d["duplicates"], d["invalid"]) == (1, 1, 2)
    # preview imports nothing
    assert client.get("/api/leads", headers=h).json()["total"] == 1
    r = client.post("/api/leads/import", json={"csv_text": CSV}, headers=h)
    d = r.json()
    assert d["imported"] == 1 and d["skipped_duplicates"] == 1 and d["skipped_invalid"] == 2
    leads = client.get("/api/leads?q=Cafe", headers=h).json()["items"]
    assert len(leads) == 1 and leads[0]["services"] == ["Social Media", "SEO"]
    # re-import: now duplicate against DB
    d = client.post("/api/leads/import", json={"csv_text": CSV}, headers=h).json()
    assert d["imported"] == 0
    sample = client.get("/api/leads/import/sample.csv", headers=h)
    assert sample.status_code == 200 and "name,contact_person" in sample.text
    bad = client.post("/api/leads/import", json={"csv_text": "foo,bar\n1,2"}, headers=h)
    assert bad.status_code == 422


def test_quotation_totals_status_tenant_print(client):
    h = fresh(client)
    lead = make_lead(client, h)
    r = client.post(f"/api/leads/{lead['id']}/quotations", json={
        "items": [{"description": "Website", "qty": "2", "rate": "10000"},
                  {"description": "SEO setup", "qty": "1", "rate": "5000.50"}],
        "discount": "500.50", "tax_percent": "18",
        "validity_date": "2027-01-15", "notes": "50% advance"}, headers=h)
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["subtotal"] == "25000.50" and q["discount"] == "500.50"
    assert q["tax"] == "4410.00" and q["total"] == "28910.00"
    assert q["number"].startswith("QT-") and q["status"] == "Draft"
    # invalid jump Draft -> Accepted
    assert client.post(f"/api/quotations/{q['id']}/status",
                       json={"status": "Accepted"}, headers=h).status_code == 422
    assert client.post(f"/api/quotations/{q['id']}/status",
                       json={"status": "Sent"}, headers=h).json()["status"] == "Sent"
    assert client.post(f"/api/quotations/{q['id']}/status",
                       json={"status": "Accepted"}, headers=h).json()["status"] == "Accepted"
    dash = client.get("/api/dashboard", headers=h).json()
    assert dash["accepted_quotation_value"] == "28910.00"
    page = client.get(q["print_url"], headers=h)
    assert page.status_code == 200 and "Amit Digital" in page.text
    assert "28,910.00" in page.text and "window.print" in page.text
    # tenant isolation
    h2 = fresh(client)
    assert client.get(f"/api/leads/{lead['id']}/quotations", headers=h2).status_code == 404
    assert client.get(q["print_url"], headers=h2).status_code == 404
    assert client.post(f"/api/quotations/{q['id']}/status",
                       json={"status": "Rejected"}, headers=h2).status_code == 404


def test_reminders_today_snooze_done(client):
    h = fresh(client)
    today = dt.date.today()
    over = make_lead(client, h, name="Overdue Co", phone="9000000002",
                     follow_up_date=(today - dt.timedelta(days=2)).isoformat(),
                     next_step="Call")
    due = make_lead(client, h, name="Due Co", phone="9000000003",
                    follow_up_date=today.isoformat())
    call = make_lead(client, h, name="Call Co", phone="9000000004",
                     status="Call Booked")
    d = client.get("/api/reminders/today", headers=h).json()
    assert [l["id"] for l in d["overdue"]] == [over["id"]]
    assert [l["id"] for l in d["due_today"]] == [due["id"]]
    assert [l["id"] for l in d["calls_booked"]] == [call["id"]]
    assert d["count"] == 2
    assert client.get("/api/dashboard", headers=h).json()["reminder_count"] == 2
    snoozed = client.post(f"/api/leads/{over['id']}/reminder/snooze", headers=h).json()
    assert snoozed["follow_up_date"] == (today + dt.timedelta(days=1)).isoformat()
    done = client.post(f"/api/leads/{due['id']}/reminder/done", headers=h).json()
    assert done["follow_up_date"] is None
    assert any("marked done" in a["note"] for a in done["activities"])
    d = client.get("/api/reminders/today", headers=h).json()
    assert d["count"] == 0


def test_public_form_creates_lead_honeypot_rate(client):
    h = fresh(client)
    embed = client.get("/api/settings/embed", headers=h).json()
    slug = embed["slug"]
    assert slug and f"/f/{slug}" in embed["form_url"]
    assert "<iframe" in embed["embed_code"]
    page = client.get(f"/f/{slug}")
    assert page.status_code == 200 and "Amit Digital" in page.text
    assert page.headers.get("x-frame-options") == "SAMEORIGIN"
    # honeypot: success message, no lead
    r = client.post(f"/api/public/form/{slug}", json={
        "name": "Bot", "phone": "9000000005", "website": "http://spam"})
    assert r.status_code == 201
    assert client.get("/api/leads", headers=h).json()["total"] == 0
    # real enquiry
    r = client.post(f"/api/public/form/{slug}", json={
        "name": "Gupta Electronics", "phone": "9812345670",
        "service": "SEO", "message": "Google par dikhna hai"})
    assert r.status_code == 201, r.text
    leads = client.get("/api/leads", headers=h).json()["items"]
    assert len(leads) == 1 and leads[0]["source"] == "website_form"
    assert leads[0]["services"] == ["SEO"]
    # no contact -> 422; unknown slug -> 404
    assert client.post(f"/api/public/form/{slug}",
                       json={"name": "No Contact"}).status_code == 422
    assert client.get("/f/nope-999").status_code == 404
    # rate limit: 5 allowed per 10 min (2 used), then 429
    codes = [client.post(f"/api/public/form/{slug}", json={
        "name": f"Lead {i}", "phone": f"98123456{i:02d}"}).status_code
        for i in range(6)]
    assert 429 in codes


def test_team_roles_and_permissions(client):
    h = fresh(client)
    r = client.post("/api/team", json={
        "name": "Helper", "email": f"helper{next(_n)}@example.com",
        "password": "password123", "role": "Member"}, headers=h)
    assert r.status_code == 201, r.text
    member = r.json()
    assert member["role"] == "Member" and member["is_active"] is True
    team = client.get("/api/team", headers=h).json()
    assert team["total"] == 2 and team["my_role"] == "Owner"
    # log in as member (same business data)
    from fastapi.testclient import TestClient
    from app.main import app
    mc = TestClient(app)
    login = mc.post("/api/auth/login", json={
        "email": member["email"], "password": "password123"})
    assert login.status_code == 200
    mh = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert mc.get("/api/me", headers=mh).json()["role"] == "Member"
    assert mc.post("/api/leads", json={"name": "Member Lead"}, headers=mh).status_code == 201
    # member cannot manage team / AI / export
    assert mc.post("/api/team", json={
        "name": "Xy", "email": f"x{next(_n)}@example.com",
        "password": "password123"}, headers=mh).status_code == 403
    assert mc.patch("/api/ai/settings", json={
        "ai_enabled": False, "ai_daily_limit": 0}, headers=mh).status_code == 403
    assert mc.get("/api/export/leads.csv", headers=mh).status_code == 403
    # owner deactivates member -> login blocked
    r = client.patch(f"/api/team/{member['id']}", json={"is_active": False}, headers=h)
    assert r.json()["is_active"] is False
    assert mc.post("/api/auth/login", json={
        "email": member["email"], "password": "password123"}).status_code == 401
    # owner cannot be deactivated
    owner_id = team["items"][0]["id"]
    assert client.patch(f"/api/team/{owner_id}",
                        json={"is_active": False}, headers=h).status_code == 422


def test_export_contents_no_secrets(client):
    h = fresh(client)
    lead = make_lead(client, h)
    client.post("/api/content", json={
        "platform": "Instagram", "topic": "SEO basics"}, headers=h)
    leads_csv = client.get("/api/export/leads.csv", headers=h)
    assert leads_csv.status_code == 200
    assert "Sharma Tailors" in leads_csv.text and "98765 43210" in leads_csv.text
    content_csv = client.get("/api/export/content.csv", headers=h)
    assert "SEO basics" in content_csv.text
    backup = client.get("/api/export/backup.json", headers=h)
    assert backup.status_code == 200
    data = json.loads(backup.text)
    assert data["leads"][0]["id"] == lead["id"]
    assert data["content"] and "knowledge_base" in data and "quotations" in data
    lowered = backup.text.lower()
    assert "password_hash" not in lowered and "gemini_api_key" not in lowered
    assert "password123" not in backup.text
    # tenant isolation: other business export has none of this data
    h2 = fresh(client)
    other = client.get("/api/export/backup.json", headers=h2).json()
    assert other["leads"] == []
