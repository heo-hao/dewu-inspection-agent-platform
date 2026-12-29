"""统一 CLI 入口：``inspection-agent <command>``。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from inspection_agent.config import Settings


def _cmd_validate_plans(settings: Settings) -> int:
    from inspection_agent.dsl.compiler import PlanRepository, compile_plan

    repo = PlanRepository.from_directory(settings.plans_dir)
    if not repo.plans:
        print(f"FAIL: no plan found under {settings.plans_dir}", file=sys.stderr)
        return 1
    for plan in repo.plans:
        dag = compile_plan(plan)
        layers = " | ".join(",".join(layer) for layer in dag.layers)
        print(f"OK  {plan.plan_id}@{plan.version}  layers: {layers}")
    print(f"OK: {len(repo.plans)} plan(s) validated")
    return 0


def _cmd_serve(settings: Settings, host: str, port: int) -> int:
    import uvicorn

    uvicorn.run("inspection_agent.api.app:app", host=host, port=port, log_level="info")
    return 0


def _cmd_eval(settings: Settings, dataset: Path, min_accuracy: float) -> int:
    from inspection_agent.eval.runner import run_eval, write_report

    report = run_eval(dataset, settings=settings)
    report_path = write_report(report, Path("artifacts") / "eval_report.md")
    print(report.render())
    print(f"report: {report_path}")
    if report.accuracy < min_accuracy:
        print(f"FAIL: accuracy {report.accuracy:.3f} < gate {min_accuracy:.3f}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inspection-agent", description="查验鉴别 Agent 平台 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("validate-plans", help="校验 config/plans 下全部 InspectionPlan")

    serve = sub.add_parser("serve", help="启动 HTTP 服务")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    ev = sub.add_parser("eval", help="离线评测并输出报告")
    ev.add_argument("--dataset", type=Path, default=None)
    ev.add_argument("--min-accuracy", type=float, default=0.8)

    args = parser.parse_args(argv)
    settings = Settings()

    if args.cmd == "validate-plans":
        return _cmd_validate_plans(settings)
    if args.cmd == "serve":
        return _cmd_serve(settings, args.host, args.port)
    if args.cmd == "eval":
        return _cmd_eval(settings, args.dataset or settings.eval_dataset, args.min_accuracy)
    return 1


if __name__ == "__main__":
    sys.exit(main())
