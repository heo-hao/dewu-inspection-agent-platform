"""CLI 与离线评测测试（覆盖率补全 + 回归门禁行为验证）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from inspection_agent.cli import main
from inspection_agent.config import Settings
from inspection_agent.domain.enums import Decision
from inspection_agent.eval.runner import (
    EvalReport,
    compute_report,
    load_dataset,
    run_eval,
    write_report,
)

pytestmark = pytest.mark.unit


# ---------- CLI ----------


def test_cli_validate_plans_succeeds(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate-plans"]) == 0
    out = capsys.readouterr().out
    assert "sneaker-default@1.0.0" in out
    assert "plan(s) validated" in out


def test_cli_validate_plans_fails_on_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import inspection_agent.cli as cli

    monkeypatch.setattr(cli, "Settings", lambda: Settings(plans_dir=tmp_path / "empty"))
    assert cli.main(["validate-plans"]) == 1


def test_cli_serve_dispatches_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    called: dict[str, object] = {}
    monkeypatch.setattr(uvicorn, "run", lambda target, **kw: called.update(target=target, **kw))
    assert main(["serve", "--host", "127.0.0.1", "--port", "9001"]) == 0
    assert called["target"] == "inspection_agent.api.app:app"
    assert called["port"] == 9001


def test_cli_eval_prints_report_and_returns_zero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["eval", "--min-accuracy", "0.0"]) == 0
    assert "离线评测报告" in capsys.readouterr().out


def test_cli_eval_returns_2_when_below_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["eval", "--min-accuracy", "1.01"]) == 2


# ---------- 评测集加载 ----------

FIXTURE_JSONL = "\n".join(
    [
        "# comment line ignored",
        "",
        json.dumps(
            {
                "sample_id": "a",
                "expected": "authentic",
                "item": {"item_id": "i1", "category": "sneaker", "sku_id": "S1"},
                "images": [{"image_id": "a-1", "role": "overview", "raw": {"anomaly": 0.0}}],
            }
        ),
        json.dumps(
            {
                "sample_id": "b",
                "expected": "counterfeit",
                "item": {"item_id": "i2", "category": "sneaker", "sku_id": "S2"},
                "images": [{"image_id": "b-1", "role": "logo", "raw": {"anomaly": 0.9}}],
            }
        ),
    ]
)


def _write_fixture(tmp_path: Path) -> Path:
    path = tmp_path / "eval.jsonl"
    path.write_text(FIXTURE_JSONL, encoding="utf-8")
    return path


def test_load_dataset_skips_comments_and_blank_lines(tmp_path: Path) -> None:
    samples = load_dataset(_write_fixture(tmp_path))
    assert [s.sample_id for s in samples] == ["a", "b"]
    assert samples[0].expected is Decision.AUTHENTIC
    assert samples[1].images[0].role.value == "logo"


def test_load_dataset_returns_empty_for_missing_file(tmp_path: Path) -> None:
    assert load_dataset(tmp_path / "absent.jsonl") == []


# ---------- 指标计算 ----------


def _row(expected: str, actual: str) -> dict:
    return {
        "sample_id": "s",
        "expected": expected,
        "actual": actual,
        "confidence": 0.9,
        "evidence_ids": ["ev_1"],
        "completeness": 1.0,
        "requires_review": actual == "manual_review",
    }


def test_compute_report_on_empty_rows() -> None:
    report = compute_report([])
    assert report.total == 0
    assert report.accuracy == 0.0


def test_compute_report_manual_review_excluded_from_accuracy() -> None:
    rows = [
        _row("authentic", "authentic"),
        _row("counterfeit", "counterfeit"),
        _row("authentic", "manual_review"),
    ]
    report = compute_report(rows)
    assert report.total == 3
    assert report.accuracy == 1.0
    assert report.manual_review_rate == pytest.approx(1 / 3, abs=1e-3)


def test_compute_report_counts_both_error_directions() -> None:
    rows = [_row("authentic", "counterfeit"), _row("counterfeit", "authentic")]
    report = compute_report(rows)
    assert report.accuracy == 0.0
    assert report.false_authentic_rate == 0.5
    assert report.false_counterfeit_rate == 0.5


def test_compute_report_evidence_chain_rate() -> None:
    rows = [_row("authentic", "authentic"), _row("authentic", "authentic")]
    rows[1]["evidence_ids"] = []
    assert compute_report(rows).evidence_chain_rate == 0.5


def test_report_markdown_contains_metrics_and_rows() -> None:
    report = EvalReport(total=1, accuracy=1.0, per_sample=[_row("authentic", "authentic")])
    md = report.to_markdown()
    assert "准确率" in md
    assert "| s | authentic | authentic |" in md


def test_write_report_creates_parent_directories(tmp_path: Path) -> None:
    path = write_report(EvalReport(total=0), tmp_path / "nested" / "report.md")
    assert path.exists()
    assert "离线评测报告" in path.read_text(encoding="utf-8")


# ---------- 端到端评测 ----------


def test_run_eval_produces_evidence_for_every_sample(tmp_path: Path) -> None:
    report = run_eval(_write_fixture(tmp_path), settings=Settings())
    assert report.total == 2
    assert report.evidence_chain_rate == 1.0
    assert all(row["evidence_ids"] for row in report.per_sample)
