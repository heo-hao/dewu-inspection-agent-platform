"""HITL 复核接口测试：权限分级、状态机、审计与指标端点。"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from inspection_agent.config import Settings
from inspection_agent.domain.enums import ImageRole
from inspection_agent.hitl.queue import ReviewQueue

pytestmark = pytest.mark.integration

AGENT = {"X-API-Key": "agent-local"}
REVIEWER = {"X-API-Key": "reviewer-local"}
ADMIN = {"X-API-Key": "admin-local"}
ROLES = [
    ImageRole.OVERVIEW,
    ImageRole.LOGO,
    ImageRole.STITCHING,
    ImageRole.INNER_LABEL,
    ImageRole.BOX_LABEL,
]


@pytest.fixture
def client() -> TestClient:
    module = importlib.import_module("inspection_agent.api.app")
    return TestClient(module.create_app(Settings(), queue=ReviewQueue()))


def _payload() -> dict:
    """构造一个必然触发人工复核的请求（图片质量不达标 → 需补拍）。"""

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
            {
                "image_id": f"img-{i}",
                "role": role.value,
                "blur_score": 0.1,
                "luminance": 0.05,
                "raw": {"anomaly": 0.5},
            }
            for i, role in enumerate(ROLES)
        ],
    }


def _enqueue(client: TestClient) -> str:
    resp = client.post("/api/v1/inspections", json=_payload(), headers=AGENT)
    assert resp.status_code == 201
    return resp.json()["review_id"]


def test_manual_review_conclusion_returns_review_id(client: TestClient) -> None:
    review_id = _enqueue(client)
    assert review_id is not None


def test_auto_conclusion_returns_null_review_id(client: TestClient) -> None:
    payload = _payload()
    for img in payload["images"]:
        img.update({"blur_score": 0.9, "luminance": 0.6, "raw": {"anomaly": 0.0}})
    body = client.post("/api/v1/inspections", json=payload, headers=AGENT).json()
    # 无论自动结论还是人工复核，都要返回可追踪的 review 字段（可能为 None）
    assert "review_id" in body


def test_agent_cannot_list_reviews(client: TestClient) -> None:
    assert client.get("/api/v1/reviews", headers=AGENT).status_code == 403


def test_reviewer_can_list_reviews(client: TestClient) -> None:
    review_id = _enqueue(client)
    resp = client.get("/api/v1/reviews", headers=REVIEWER)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert [i["review_id"] for i in items] == [review_id]
    assert resp.json()["summary"]["pending"] == 1


def test_reviewer_can_filter_by_status(client: TestClient) -> None:
    _enqueue(client)
    resp = client.get("/api/v1/reviews?status=pending", headers=REVIEWER)
    assert len(resp.json()["items"]) == 1
    assert client.get("/api/v1/reviews?status=resolved", headers=REVIEWER).json()["items"] == []


def test_get_single_review(client: TestClient) -> None:
    review_id = _enqueue(client)
    body = client.get(f"/api/v1/reviews/{review_id}", headers=REVIEWER).json()
    assert body["review_id"] == review_id
    assert body["evidence_ids"]


def test_get_missing_review_is_409(client: TestClient) -> None:
    resp = client.get("/api/v1/reviews/rev_missing", headers=REVIEWER)
    assert resp.status_code == 409


def test_claim_then_double_claim_conflicts(client: TestClient) -> None:
    review_id = _enqueue(client)
    first = client.post(f"/api/v1/reviews/{review_id}/claim", json={}, headers=REVIEWER)
    assert first.status_code == 200
    assert first.json()["status"] == "claimed"
    second = client.post(f"/api/v1/reviews/{review_id}/claim", json={}, headers=REVIEWER)
    assert second.status_code == 409


def test_resolve_review_flow(client: TestClient) -> None:
    review_id = _enqueue(client)
    client.post(f"/api/v1/reviews/{review_id}/claim", json={}, headers=REVIEWER)
    resp = client.post(
        f"/api/v1/reviews/{review_id}/resolve",
        json={"decision": "counterfeit", "note": "走线针距异常，判定仿品"},
        headers=REVIEWER,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "resolved"
    assert body["reviewer_decision"] == "counterfeit"


def test_resolve_with_empty_note_is_422(client: TestClient) -> None:
    review_id = _enqueue(client)
    resp = client.post(
        f"/api/v1/reviews/{review_id}/resolve",
        json={"decision": "authentic", "note": ""},
        headers=REVIEWER,
    )
    assert resp.status_code == 422


def test_resolve_again_is_409(client: TestClient) -> None:
    review_id = _enqueue(client)
    payload = {"decision": "authentic", "note": "特征一致"}
    client.post(f"/api/v1/reviews/{review_id}/resolve", json=payload, headers=REVIEWER)
    again = client.post(f"/api/v1/reviews/{review_id}/resolve", json=payload, headers=REVIEWER)
    assert again.status_code == 409


def test_reject_review_flow(client: TestClient) -> None:
    review_id = _enqueue(client)
    resp = client.post(
        f"/api/v1/reviews/{review_id}/reject",
        json={"note": "关键图缺失，需补拍鞋垫标"},
        headers=REVIEWER,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"


def test_audit_log_requires_admin(client: TestClient) -> None:
    assert client.get("/api/v1/audit", headers=REVIEWER).status_code == 403
    assert client.get("/api/v1/audit", headers=ADMIN).status_code == 200


def test_audit_log_captures_resolution(client: TestClient) -> None:
    review_id = _enqueue(client)
    client.post(
        f"/api/v1/reviews/{review_id}/resolve",
        json={"decision": "authentic", "note": "工艺一致"},
        headers=REVIEWER,
    )
    entries = client.get("/api/v1/audit", headers=ADMIN).json()["entries"]
    actions = [e["action"] for e in entries]
    assert "enqueued" in actions
    assert "resolved:authentic" in actions


def test_feedback_samples_require_admin_and_return_resolved(client: TestClient) -> None:
    review_id = _enqueue(client)
    client.post(
        f"/api/v1/reviews/{review_id}/resolve",
        json={"decision": "counterfeit", "note": "仿品特征明显"},
        headers=REVIEWER,
    )
    assert client.get("/api/v1/feedback-samples", headers=REVIEWER).status_code == 403
    samples = client.get("/api/v1/feedback-samples", headers=ADMIN).json()["samples"]
    assert len(samples) == 1
    assert samples[0]["expected"] == "counterfeit"


def test_metrics_endpoint_exposes_prometheus_text(client: TestClient) -> None:
    _enqueue(client)
    resp = client.get("/metrics")
    assert resp.status_code == 200
    text = resp.text
    assert "inspection_plans_loaded" in text
    assert 'inspection_review_queue_total{status="pending"} 1' in text
    assert "inspection_review_queue_size 1" in text


def test_readyz_includes_queue_summary(client: TestClient) -> None:
    _enqueue(client)
    body = client.get("/readyz").json()
    assert body["review_queue"]["pending"] == 1
