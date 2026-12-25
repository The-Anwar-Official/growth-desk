"""Website-skill polish: IST dates, clean errors, confirm password, UI hooks."""
import datetime as dt
import itertools

from app.main import today_ist
from app.models import IST
from tests.conftest import register

_n = itertools.count(5000)


def fresh(client):
    return register(client, f"polish{next(_n)}@example.com")


def test_today_is_india_time():
    assert today_ist() == dt.datetime.now(IST).date()
    assert IST.utcoffset(None) == dt.timedelta(hours=5, minutes=30)


def test_reminders_and_overdue_use_ist_today(client):
    h = fresh(client)
    today = today_ist()
    for name, when in [("Due Co", today),
                       ("Late Co", today - dt.timedelta(days=1))]:
        r = client.post("/api/leads", headers=h, json={
            "name": name, "source": "referral",
            "follow_up_date": when.isoformat()})
        assert r.status_code == 201, r.text
    d = client.get("/api/reminders/today", headers=h).json()
    assert d["date"] == today.isoformat()
    assert [l["name"] for l in d["due_today"]] == ["Due Co"]
    assert [l["name"] for l in d["overdue"]] == ["Late Co"]
    dash = client.get("/api/dashboard", headers=h).json()
    assert dash["follow_ups_due_today"] == 1
    assert dash["overdue_follow_ups"] == 1


def test_validation_error_is_clean_never_error_422(client):
    r = client.post("/api/auth/register", json={
        "business_name": "Short Pass Co", "name": "Amit",
        "email": f"short{next(_n)}@example.com", "password": "abc"})
    assert r.status_code == 422
    msg = r.json()["error"]["message"]
    assert "422" not in msg
    assert "at least 8" in msg
    r = client.post("/api/auth/register", json={"email": "x@example.com"})
    assert r.status_code == 422
    assert "422" not in r.json()["error"]["message"]


def test_register_confirm_password(client):
    email = f"confirm{next(_n)}@example.com"
    r = client.post("/api/auth/register", json={
        "business_name": "Confirm Co", "name": "Amit", "email": email,
        "password": "password123", "confirm_password": "different123"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "password_mismatch"
    r = client.post("/api/auth/register", json={
        "business_name": "Confirm Co", "name": "Amit", "email": email,
        "password": "password123", "confirm_password": "password123"})
    assert r.status_code == 200, r.text


def test_unknown_route_clean_error(client):
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert r.json()["error"]["message"] == "Not found"


def test_index_has_roman_toast_password_and_money_hooks(client):
    html = client.get("/").text
    for marker in ['data-lang="roman"', 'data-lang="hi"', 'id="toasts"',
                   'id="aPass2"', 'data-pw="aPass"', 'id="topLogin"',
                   'id="topRegister"', "fmtMoney", "toastOk", "toastErr",
                   "Ho gaya", "Nahi hua", "हो गया"]:
        assert marker in html, marker
    assert "Error 422" not in html
