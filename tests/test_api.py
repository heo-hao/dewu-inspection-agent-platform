"""FastAPI 接口层测试：鉴权、错误模型、就绪探针。"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from inspection_agent.config import Settings
from inspection_agent.domain.enums import ImageRole


@pytest.fixture
def client() -> TestClient:
    module = importlib.import_module("inspection_agent.api.app")
    app = module.create_app(Settings())
    return TestClient(app)


def _payload() -> dict:
    return {
        "item": {
            "item_id": "i-1",
            "category": "sneaker",
            "sku_id": "SKU-1",
            "model_code": "DZ5485-612",
            "production_batch": "2025Q1",
            "factory_code": "XC",
        },
        "images": [
            {"image_id": f"img-{i}", "role": role.value, "raw": {"anomaly": 0.0}}
            for i, role in enumerate(
                [
                    ImageRole.OVERVIEW,
                    ImageRole.LOGO,
                    ImageRole.STITCHING,
                    ImageRole.INNER_LABEL,
                    ImageRole.BOX_LABEL,
                ]
            )
        ],
    }


@pytest.mark.integration
def test_healthz(client: TestClient) -> None:
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.integration
def test_readyz_reports_loaded_assets(client: TestClient) -> None:
    body = client.get("/readyz").json()
    assert body["plans"] >= 2
    assert body["knowledge_docs"] >= 3


@pytest.mark.integration
def test_missing_api_key_is_401(client: TestClient) -> None:
    resp = client.post("/api/v1/inspections", json=_payload())
    assert resp.status_code == 401


@pytest.mark.integration
def test_invalid_api_key_is_401(client: TestClient) -> None:
    resp = client.post("/api/v1/inspections", json=_payload(), headers={"X-API-Key": "bogus"})
    assert resp.status_code == 401


@pytest.mark.integration
def test_higher_role_inherits_agent_permission(client: TestClient) -> None:
    """角色为层级模型：reviewer/admin 权限 >= agent，可提交任务。"""

    resp = client.post(
        "/api/v1/inspections", json=_payload(), headers={"X-API-Key": "reviewer-local"}
    )
    assert resp.status_code == 201


@pytest.mark.integration
def test_agent_role_creates_inspection(client: TestClient) -> None:
    resp = client.post("/api/v1/inspections", json=_payload(), headers={"X-API-Key": "agent-local"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["plan_id"].startswith("sneaker-default@")
    conclusion = body["conclusion"]
    assert conclusion["evidence_ids"]
    assert "citations" in conclusion
    assert 0.0 <= conclusion["confidence"] <= 1.0


@pytest.mark.integration
def test_invalid_payload_is_422(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/inspections",
        json={"item": {"item_id": "x", "category": "not-a-category", "sku_id": "s"}},
        headers={"X-API-Key": "agent-local"},
    )
    assert resp.status_code == 422


@pytest.mark.unit
def test_api_key_map_parsing() -> None:
    settings = Settings(api_keys="a:agent, b:reviewer ,broken")
    assert settings.api_key_map() == {"a": "agent", "b": "reviewer"}
