from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_check():
    """Test that /health returns 200 and expected JSON shape."""
    response = client.get("/health")

    assert response.status_code == 200

    data = response.json()
    assert "status" in data
    assert "env" in data
    assert data["status"] == "ok"
    assert data["env"] in ["development", "production"]


def test_webhooks_route_mounted():
    """Smoke test: /webhooks/meta is registered on the real app.

    No params → 403 from the route handler; a 404 would mean the router
    isn't mounted.
    """
    response = client.get("/webhooks/meta")

    assert response.status_code == 403
