from datetime import date

import pytest
from fastapi.testclient import TestClient

import hotel_agent.api as api_module
import hotel_agent.graph as graph_module
from hotel_agent.api import app
from hotel_agent.config import Settings


@pytest.fixture
def client(monkeypatch, settings: Settings):
    monkeypatch.setattr(graph_module, "get_settings", lambda: settings)
    monkeypatch.setattr(api_module, "get_settings", lambda: settings)
    return TestClient(app)


QUERY = {
    "location": "Goa",
    "checkin": date(2026, 12, 20).isoformat(),
    "checkout": date(2026, 12, 23).isoformat(),
    "adults": 2,
}


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "Goa" in body["demo_cities"]


def test_compare_structured_query(client):
    response = client.post("/compare", json={"query": QUERY, "mode": "mock"})
    assert response.status_code == 200
    body = response.json()
    assert len(body["ranked"]) == 5
    assert body["narrative"]
    assert body["mode"] == "mock"


def test_compare_natural_language(client):
    response = client.post("/compare", json={"request": "2 nights in Manali for 2"})
    assert response.status_code == 200
    body = response.json()
    assert body["query"]["location"].lower() == "manali"


def test_rejects_both_inputs(client):
    response = client.post("/compare", json={"request": "Goa", "query": QUERY})
    assert response.status_code == 422


def test_rejects_bad_dates(client):
    bad = {**QUERY, "checkout": "2026-12-19"}
    response = client.post("/compare", json={"query": bad})
    assert response.status_code == 422
