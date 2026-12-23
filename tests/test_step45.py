import datetime as dt
from tests.conftest import register

TODAY = dt.date.today()


def make_content(client, auth, **kw):
    body = {"platform": "Instagram", "topic": "SEO basics for shops",
            "format": "Reel/Short", "purpose": "educate",
            "audience": "local businesses", "status": "Idea"}
    body.update(kw)
    r = client.post("/api/content", json=body, headers=auth)
    assert r.status_code == 201, r.text
    return r.json()


def make_lead(client, auth, **kw):
    body = {"name": "Shop", "source": "instagram", "status": "New",
            "services": ["SEO"]}
    body.update(kw)
    r = client.post("/api/leads", json=body, headers=auth)
    assert r.status_code == 201, r.text
    return r.json()


def test_content_crud_filters_and_validation(client, auth):
    a = make_content(client, auth)
    make_content(client, auth, platform="YouTube", topic="Website speed")
    r = client.get("/api/content?platform=Instagram", headers=auth)
    assert r.json()["total"] == 1
    r = client.get("/api/content?q=speed", headers=auth)
    assert r.json()["total"] == 1
    bad = client.post("/api/content", json={"platform": "TikTok", "topic": "x"},
                      headers=auth)
    assert bad.status_code == 422
    r = client.patch(f"/api/content/{a['id']}", headers=auth, json={
        "platform": "Instagram", "topic": "SEO basics updated",
        "format": "Carousel", "status": "Idea"})
    assert r.json()["topic"] == "SEO basics updated"
    r = client.delete(f"/api/content/{a['id']}", headers=auth)
    assert r.json()["archived"] is True
    assert client.get("/api/content", headers=auth).json()["total"] == 1


def test_content_transitions_approval_and_publish(client, auth):
    c = make_content(client, auth)
    # Idea -> Published is not allowed
    r = client.post(f"/api/content/{c['id']}/transition",
                    json={"status": "Published"}, headers=auth)
    assert r.status_code == 422
    for status in ("Draft", "In Review"):
        r = client.post(f"/api/content/{c['id']}/transition",
                        json={"status": status}, headers=auth)
        assert r.status_code == 200, r.text
    queue = client.get("/api/content/approval-queue", headers=auth).json()
    assert queue["total"] == 1
    r = client.post(f"/api/content/{c['id']}/approve", headers=auth)
    assert r.json()["status"] == "Approved"
    client.post(f"/api/content/{c['id']}/transition",
                json={"status": "Scheduled"}, headers=auth)
    r = client.post(f"/api/content/{c['id']}/transition", headers=auth,
                    json={"status": "Published",
                          "published_url": "https://instagram.com/p/demo"})
    assert r.json()["status"] == "Published"
    assert r.json()["published_url"].startswith("https://")
    # reject path
    c2 = make_content(client, auth, topic="Another", status="Draft")
    client.post(f"/api/content/{c2['id']}/transition",
                json={"status": "In Review"}, headers=auth)
    r = client.post(f"/api/content/{c2['id']}/reject", headers=auth)
    assert r.json()["status"] == "Rejected"


def test_content_calendar_and_date_filter(client, auth):
    when = dt.datetime.combine(TODAY + dt.timedelta(days=1),
                               dt.time(10, 0), tzinfo=dt.timezone.utc)
    make_content(client, auth, scheduled_at=when.isoformat())
    make_content(client, auth, topic="Unscheduled idea")
    cal = client.get(f"/api/content/calendar?start={TODAY.isoformat()}&days=7",
                     headers=auth).json()
    tomorrow = (TODAY + dt.timedelta(days=1)).isoformat()
    assert len(cal["calendar"][tomorrow]) == 1
    assert len(cal["unscheduled"]) == 1
    r = client.get(f"/api/content?date_from={tomorrow}&date_to={tomorrow}",
                   headers=auth)
    assert r.json()["total"] == 1


def test_draft_helper_template(client, auth):
    r = client.post("/api/content/draft-helper", headers=auth, json={
        "topic": "Google Business Profile", "platform": "Instagram",
        "format": "Carousel", "purpose": "educate",
        "audience": "local businesses"})
    d = r.json()
    assert "Google Business Profile" in d["caption"]
    assert len(d["angles"]) >= 3 and "not AI" in d["note"]


def test_kb_crud_and_assistant_match_handoff_lead_capture(client, auth):
    r = client.post("/api/kb", headers=auth, json={
        "topic": "Website price", "question": "Website banane ka price kya hai?",
        "answer": "Website price depends on pages and features. "
                  "Share your requirement and we will quote clearly.",
        "keywords": "website, price, cost, charges"})
    assert r.status_code == 201, r.text
    entry_id = r.json()["id"]
    # match
    r = client.post("/api/assistant/chat", headers=auth,
                    json={"message": "What is your website price?"})
    d = r.json()
    assert d["handoff"] is False and "depends on pages" in d["answer"]
    # no match -> handoff, no invented answer
    r = client.post("/api/assistant/chat", headers=auth,
                    json={"message": "Do you sell shoes in bulk?"})
    assert r.json()["handoff"] is True
    # lead capture with details
    r = client.post("/api/assistant/chat", headers=auth, json={
        "message": "Website cost chahiye", "name": "Ramesh Sweets",
        "phone": "9876543210", "service": "Web Development"})
    assert r.json()["lead_created"]
    leads = client.get("/api/leads?q=Ramesh", headers=auth).json()
    assert leads["total"] == 1
    assert leads["items"][0]["source"] == "website_form"
    # edit + archive KB
    r = client.patch(f"/api/kb/{entry_id}", headers=auth, json={
        "topic": "Website price", "answer": "Updated approved answer.",
        "keywords": "website, price"})
    assert r.json()["answer"] == "Updated approved answer."
    client.delete(f"/api/kb/{entry_id}", headers=auth)
    assert client.get("/api/kb", headers=auth).json()["total"] == 0


def test_reports_calculations(client, auth):
    make_lead(client, auth, name="A", phone="9000000001", status="Contacted",
              source="instagram")
    make_lead(client, auth, name="B", phone="9000000002", status="Replied",
              source="referral", services=["SEO", "Web Development"],
              follow_up_date=(TODAY - dt.timedelta(days=1)).isoformat())
    make_lead(client, auth, name="C", phone="9000000003", status="Qualified",
              source="instagram")
    make_lead(client, auth, name="D", phone="9000000004", status="New", source="other")
    make_content(client, auth, status="Published", platform="YouTube")
    make_content(client, auth, topic="Review me", status="In Review")
    rep = client.get("/api/reports/overview", headers=auth).json()
    assert rep["leads_total"] == 4
    assert rep["leads_by_source"]["instagram"] == 2
    assert rep["leads_by_service"]["SEO"] == 4
    assert rep["contacted"] == 3 and rep["replied"] == 2
    assert rep["reply_rate_percent"] == 66.7
    assert rep["qualified"] == 1 and rep["follow_ups_overdue"] == 1
    assert rep["content_published"] == 1 and rep["content_in_review"] == 1
    assert rep["content_by_platform"]["YouTube"] == 1
    assert rep["activity"]["leads_created_7d"] == 4


def test_tenant_isolation_content_kb_reports(client, auth):
    c = make_content(client, auth)
    kb = client.post("/api/kb", headers=auth, json={
        "topic": "Secret price", "answer": "Only for us.",
        "keywords": "secretprice"}).json()
    make_lead(client, auth, name="Private Lead", phone="9111111111")
    other = register(client, "other45@example.com", business="Other Co")
    assert client.get("/api/content", headers=other).json()["total"] == 0
    assert client.get(f"/api/content/{c['id']}", headers=other).status_code == 404
    assert client.post(f"/api/content/{c['id']}/approve",
                       headers=other).status_code == 404
    assert client.get("/api/kb", headers=other).json()["total"] == 0
    assert client.patch(f"/api/kb/{kb['id']}", headers=other, json={
        "topic": "x", "answer": "y"}).status_code == 404
    # assistant of other business cannot use our KB
    r = client.post("/api/assistant/chat", headers=other,
                    json={"message": "secretprice batao"})
    assert r.json()["handoff"] is True
    rep = client.get("/api/reports/overview", headers=other).json()
    assert rep["leads_total"] == 0 and rep["content_total"] == 0


def test_content_requires_auth_and_csrf(client):
    assert client.get("/api/content").status_code == 401
    assert client.get("/api/reports/overview").status_code == 401
    assert client.post("/api/assistant/chat",
                       json={"message": "hi"}).status_code == 401
