# 得物商品查验鉴别 Agent 平台

> Dewu Inspection Agent Platform —— 面向鞋类 / 箱包 / 腕表等品类的**多模态证据查验鉴别**平台。
> 以 `InspectionPlan` DSL 声明「不同品类需要查什么」，用 LangGraph 编排 DAG，多模型证据融合后**在证据不足或冲突时一律降级人工复核**，Agent 绝不代替鉴别师给出真伪结论。

[![CI](https://github.com/heo-hao/dewu-inspection-agent-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/heo-hao/dewu-inspection-agent-platform/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![license](https://img.shields.io/badge/license-Apache--2.0-green)

## 1. 问题定义

传统查验链路（先鉴别、后发货）存在四个结构性缺陷：

| 痛点 | 平台解法 |
| --- | --- |
| 品类鉴别点差异大，固定流程容易漏检 | `InspectionPlan` DSL：按品类/型号/批次声明步骤与必查证据，编译为 DAG |
| 图片模糊/强反光/遮挡导致误判 | 图像质量 Agent 前置拦截，不达标直接要求补拍，不把脏数据喂给模型 |
| 单模型置信度不可比，容易过度自信 | 温度校准（temperature scaling）+ 加权 Log-Odds 融合 + 冲突检测 |
| 新模式/新批次被误判为假 | 分布外（OOD）样本识别，命中即转人工并沉淀为反馈样本 |

## 2. 架构

```
                ┌──────────────────────────────────────────────┐
  HTTP 请求 ───▶│ FastAPI  (鉴权 / 幂等 / 统一错误模型 / 指标)   │
                └───────────────────┬──────────────────────────┘
                                    ▼
                        ┌───────────────────────┐
                        │  InspectionPipeline   │
                        └───────────┬───────────┘
                                    ▼
        ┌───────────────────────────────────────────────────────┐
        │ Supervisor：按 category/model/batch 解析并编译 Plan     │
        │            InspectionPlan DSL → 分层 DAG                │
        └───────────────────────────────────────────────────────┘
                                    ▼
   ┌──────────────┬──────────────┬──────────────┬───────────────┐
   │ ImageQuality │  OCR Agent   │ VisualModel  │ RetrievalAgent│
   │   Agent      │ (标签/序列号) │ (Qwen3-VL等) │ (Hybrid RAG)  │
   └──────┬───────┴──────┬───────┴──────┬───────┴───────┬───────┘
          └──────────────┴──────────────┴───────────────┘
                                    ▼
                    ┌───────────────────────────────┐
                    │ Fusion：温度校准 + Log-Odds    │
                    │ 冲突检测 / OOD 识别 / 证据门禁  │
                    └───────────────┬───────────────┘
                ┌───────────────────┴───────────────────┐
                ▼                                       ▼
        ┌───────────────┐                      ┌────────────────┐
        │  自动结论      │  (仅高置信 + 无冲突)  │  HITL 人工复核  │
        │  附证据链      │                      │  队列 / RBAC    │
        └───────────────┘                      └────────────────┘
```

详细设计见 [`docs/architecture.md`](docs/architecture.md)，决策记录见 [`docs/adr/`](docs/adr/)。

## 3. 快速开始

```bash
# 1) 安装（Python 3.11+）
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"

# 2) 校验所有 InspectionPlan
.venv/Scripts/python.exe -m inspection_agent.cli validate-plans

# 3) 跑测试（含覆盖率门禁 85%）
.venv/Scripts/python.exe -m pytest

# 4) 离线评测（评测集 -> 报告）
.venv/Scripts/python.exe -m inspection_agent.cli eval

# 5) 启动服务
.venv/Scripts/python.exe -m inspection_agent.cli serve --port 8000
curl -H "X-API-Key: agent-local" http://127.0.0.1:8000/readyz
```

## 4. 核心设计约定

- **可追溯**：结论必带 `evidence_ids` 与 `citations`，任何自动结论都能回溯到原始图片、模型版本与知识条目。
- **拒绝硬判**：无模型证据 / 模型冲突 / 证据链完整度不足 / OOD → 一律 `manual_review`。
- **可复现**：默认使用 `FakeModelProvider`（输入哈希决定输出），离线单测零外部依赖。
- **幂等**：每个工具调用以 `task_id` 幂等缓存，超时可重试且不重复计费。
- **门禁**：ruff + mypy strict + pytest 覆盖率 ≥ 85% + 评测回归门禁，CI 全部强制。

## 5. 目录结构

```
src/inspection_agent/
├── domain/        # 领域模型与枚举（唯一事实来源）
├── dsl/           # InspectionPlan DSL：schema 校验 + DAG 编译 + 计划仓库
├── agents/        # 图像质量 / OCR / 视觉鉴别 Agent
├── fusion/        # 温度校准 + 加权 Log-Odds 融合 + OOD 识别
├── kb/            # Hybrid RAG（BM25 + 向量哈希 RRF 融合）
├── models/        # 模型提供方（Fake / Qwen3-VL OpenAI 兼容）
├── graph/         # LangGraph 编排与端到端管线
├── tools/         # task_id 幂等检查点执行器
├── eval/          # 离线评测、指标与回归门禁
├── api/           # FastAPI 接口层
└── cli.py         # 统一命令行入口
config/
├── plans/         # InspectionPlan DSL 资产（sneaker/bag/...）
├── knowledge/     # 鉴别知识库（Markdown，参与检索与引用）
└── eval/          # 标注评测集
```

## 6. 配置

全部配置可由环境变量覆盖，前缀 `INSPECTION_`，见 [`.env.example`](.env.example)。
缺省 `INSPECTION_MODEL_PROVIDER=fake`，不会发起任何外部模型调用。

## 7. 许可证

Apache-2.0
