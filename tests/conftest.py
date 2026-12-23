import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + tempfile.mktemp(suffix=".db")

import pytest
from fastapi.testclient import TestClient
from app.db import init_db
from app.main import app

init_db()


@pytest.fixture()
def client():
    return TestClient(app)


def register(client, email, business="Amit Digital"):
    r = client.post("/api/auth/register", json={
        "business_name": business, "name": "Amit", "email": email,
        "password": "password123"})
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["csrf_token"]}


_counter = [0]


@pytest.fixture()
def auth(client):
    _counter[0] += 1
    return register(client, f"amit{_counter[0]}@example.com")
