from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_exposes_category_controls():
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert 'id="classifiedCount"' in response.text
        assert 'data-filter="network"' in response.text
        assert 'data-filter="computer"' in response.text
        assert 'data-filter="smart_home"' in response.text
        assert 'data-filter="unknown"' in response.text


def test_category_summary_endpoint():
    with TestClient(app) as client:
        response = client.get("/categories")
        assert response.status_code == 200
        payload = response.json()
        assert set(payload) == {"counts", "classified", "unknown", "total"}
        assert payload["total"] == payload["classified"] + payload["unknown"]
