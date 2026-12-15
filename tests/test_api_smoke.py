from __future__ import annotations

from fastapi.testclient import TestClient

from companion.app import create_app


def test_companion_api_smoke() -> None:
    app = create_app(enable_watchers=False)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/characters").status_code == 200
        assert client.get("/api/scans").status_code == 200
        assert client.get("/api/market").status_code == 200

        craft_resp = client.get("/api/crafting/overview")
        assert craft_resp.status_code == 200
        data = craft_resp.json()
        assert "playbooks" in data
        assert "materials" in data