# 架构设计说明书

> 得物商品查验鉴别 Agent 平台 · v0.2
> 读者：平台研发、算法、鉴别师团队、SRE

## 1. 目标与非目标

### 1.1 目标

| 能力 | 说明 | 对应痛点 |
| --- | --- | --- |
| 动态查验计划 | 不同品类走不同的 `InspectionPlan`，按型号/批次细化 | 品类鉴别点差异大 |
| 证据门禁 | 缺图/模糊/反光/遮挡 → 直接要求补拍 | 固定流程易漏检 |
| 多模型证据融合 | 温度校准 + 加权 Log-Odds + 冲突检测 | 单模型置信度不可比 |
| 分布外识别 | 新款式/新批次自动降级人工 | 新模式被误判 |
| HITL 闭环 | 复核队列 + 审计 + 反馈样本 | 风险决策需可追溯 |
| 离线评测 | 评测集 → 指标 → 回归门禁 | 上线风险控制 |

### 1.2 非目标（本仓库范围内不做）

- **不做最终真伪结论的自动化免责**：Agent 只输出"建议 + 证据链"，高风险一律转人工。
- **不包含真实模型权重与训练流程**：仅提供适配器接口与可复现 Fake 实现。
- **不包含真实鉴别知识库全量数据**：只放样例文档演示检索与引用链路。

## 2. 分层架构

```
┌──────────────────────────────────────────────────────────────┐
│ 接口层  api/app.py                                          │
│ 鉴权(RBAC) · 幂等 · /inspections · /reviews · /audit · /metrics │
└────────────────────────────┬─────────────────────────────────┘
                             ▼
┌──────────────────────────────────────────────────────────────┐
│ 编排层  graph/pipeline.py · graph/workflow.py               │
│ Supervisor 路由 → DAG 分层执行 → 策略节点                    │
└────────────┬────────────────────────────────┬────────────────┘
             ▼                                ▼
┌───────────────────────────┐   ┌──────────────────────────────┐
│ Agent 层  agents/*        │   │ 融合层  fusion/*             │
│ image_quality / ocr      │   │ engine: 温度校准 + Log-Odds   │
│ visual (并发判别点)       │   │ ood: 分布外识别               │
└────────────┬──────────────┘   └──────────────────────────────┘
             ▼
┌───────────────────────────┐   ┌──────────────────────────────┐
│ 能力层  kb/ · models/     │   │ 支撑层  tools/ · hitl/       │
│ Hybrid RAG · 模型适配器    │   │ 幂等执行器 · 复核队列 · 审计  │
└───────────────────────────┘   └──────────────────────────────┘
             ▼
┌──────────────────────────────────────────────────────────────┐
│ 领域层  domain/models.py · domain/enums.py （唯一事实来源）   │
└──────────────────────────────────────────────────────────────┘
```

**依赖规则（单向）**：`api → graph → agents/fusion → kb/models → domain`。
任何下层模块不得导入上层模块；`domain` 不允许依赖任何业务模块。

## 3. InspectionPlan DSL

### 3.1 设计动机

品类鉴别点差异大，若把流程写死在代码里，每上一款新品都要改代码发版。
DSL 让"查什么"成为**可版本化资产**，运行时由编译器转成 DAG。

### 3.2 结构

```yaml
plan_id: sneaker-default      # 业务线-用途
version: 1.0.0                # 语义化版本
applies_to:                   # 匹配范围（越具体优先级越高）
  category: sneaker
  model_codes: [DZ5485-612]
required_evidence: [overview, logo, stitching, inner_label, box_label]
gates:                        # 门禁：不达标则不得继续
  - id: quality-gate
    when: before_fusion
    min_quality: 0.45
    on_fail: request_resupply
steps:                        # 步骤间用 needs 声明依赖
  - id: image_quality
    kind: image_quality
  - id: ocr
    kind: ocr
    needs: [image_quality]
weights:                      # 判别点权重（参与 Log-Odds 融合）
  logo_contour: 1.4
```

### 3.3 编译流程

1. **解析**：`yaml.safe_load` → Pydantic `InspectionPlan`（`extra="forbid"`，字段漂移即报错）。
2. **校验**：重复 step id、悬空依赖、自依赖、依赖环（迭代式 DFS 三色标记）、重复 gate id。
3. **分层**：Kahn 拓扑排序 → `layers`，同层节点可并发。
4. **解析计划**：`PlanRepository.resolve()` 按 `specificity()`（型号/批次/工厂约束条数）排序取最匹配。

### 3.4 版本与灰度

计划版本写入结论的 `model_or_policy_version`，因此任何结论都能回答
"当时是哪个版本的规则产出的"。新版计划可在 `applies_to.model_codes` 上做白名单灰度。

## 4. 编排与稳定性

- **Supervisor**：按 `category/model_code/production_batch/factory_code` 选计划并编译 DAG。
- **DAG 执行**：按 layer 顺序执行；同层节点天然可并发（视觉判别点使用 `asyncio.Semaphore` 限流）。
- **幂等**：`IdempotentExecutor.run(task_id, ...)` 以 `sha256(request_id|feature)[:24]` 为键缓存成功结果，
  重试/重启不会重复计费；状态机记录 `running → succeeded/failed/timeout`。
- **超时与降级**：单个判别点超时仅跳过该点（不拖垮整单），
  但**所有判别点都失败时必须转人工**（`视觉模型全部失败，转人工复核`）。
- **检查点**：LangGraph 的 checkpointer 用于跨节点恢复；结论、证据、引用全部可 JSON 序列化。

## 5. 证据融合算法

### 5.1 温度校准

单模型输出的 `p = P(伪造|x)` 往往过度自信。用温度 `T` 缩放：

```
logit_cal = logit(p) / T ,   p_cal = sigmoid(logit_cal)
```

`T > 1` 压平分布（该模型过度自信），`T < 1` 放大差异。`T` 由验证集拟合，随模型版本存储。

### 5.2 加权 Log-Odds 融合

```
L = logit(prior) + Σ_i  w_i · logit(p_cal_i)
P_fused = sigmoid(L)
```

用 log-odds 而非概率平均的原因：概率平均不可交换（换序/换批权重含义不一致），
log-odds 让"证据强度可加"，且天然支持不同数量级模型的自由组合。

### 5.3 冲突与一致度

- **一致度** `agreement = max(W_fake, W_real) / (W_fake + W_real)`，按权重而非票数。
- **冲突度** 由"分布熵 × 两派平衡度"合成，`>= 0.35` 判为冲突。
- **决策规则**：
  - `P_fused >= 0.85` 且无冲突且一致度达标 → `counterfeit`
  - `P_fused <= 0.15` 且无冲突且一致度达标 → `authentic`
  - 其余（含无证据、冲突、margin 不足）→ `manual_review`

### 5.4 分布外（OOD）识别

未知型号是新品被误判的主因，因此取 `score = max(未知度, 混合分)` 而非纯加权：
型号未登记直接贡献 0.85，远超 0.6 阈值，保证新品必然转人工；
批次/工厂未知、嵌入距离大、模型置信度低作为辅助信号。

### 5.5 证据链完整度门禁

`evidence_chain_completeness` = (质量 / OCR / 视觉 / 检索 四类证据覆盖数) / 4，
视觉证据置信度不足时再打 0.8 折。`< 0.6` → 强制 `manual_review`。

## 6. Hybrid RAG

两路召回 + RRF 融合，零外部依赖可离线复现：

| 路 | 实现 | 作用 |
| --- | --- | --- |
| 词法 | BM25（k1=1.5, b=0.75），中文按字切分 | 精确术语命中（"中底走线"） |
| 语义 | blake2b 哈希嵌入 + 余弦相似度 | 近义/改写召回 |
| 融合 | Reciprocal Rank Fusion（k=60） | 消除两路分数量纲差异 |

生产可替换为 Milvus + Elasticsearch；接口 `KnowledgeBase.search(query, top_k) -> list[Citation]` 不变。
任何召回结果都以 `doc_id` 写入结论的 `citations`，支持回溯到原始知识条目。

## 7. HITL 与 RBAC

### 7.1 角色权限（层级模型）

| 角色 | 权限 | 典型 API Key（本地） |
| --- | --- | --- |
| `agent` | 提交查验、读结论 | `agent-local` |
| `reviewer` | 以上 + 认领/裁决/退回复核 | `reviewer-local` |
| `admin` | 以上 + 审计日志、反馈样本、评测 | `admin-local` |

鉴权：`X-API-Key` → 角色映射（`INSPECTION_API_KEYS`），未知 key 401，角色不足 403。

### 7.2 复核状态机

```
        enqueue                 claim                resolve
  (自动) ──────▶ PENDING ──────────────▶ CLAIMED ─────────────▶ RESOLVED
                   │                                             ▲
                   │                    resolve（可跳过认领）      │
                   └─────────────────────────────────────────────┘
                   │
                   │ reject（退回补拍/补料）
                   ▼
                REJECTED
```

- 重复认领 / 已结案再操作 → **409**；
- 裁决必须给出具体结论（不能又是 `manual_review`）且必须带理由 → 否则 **422**；
- 每次迁移写 append-only 审计（`enqueued / claimed / resolved:<decision> / rejected`）；
- `RESOLVED` 条目自动进入 `feedback_samples()`，用于评测集增量与知识库更新。

## 8. 可观测性

- `/metrics` 暴露 Prometheus 文本指标：计划数、知识文档数、队列按状态分布、队列总长。
- `/healthz`（存活）与 `/readyz`（就绪：返回已加载资产与队列快照）。
- 结构化日志（structlog）预留接入；生产可挂 OpenTelemetry exporter（`INSPECTION_OTEL_EXPORTER`）。

## 9. 评测与回归门禁

| 指标 | 定义 | 门禁建议 |
| --- | --- | --- |
| accuracy | 自动结论中判对的比例（人工复核不计入分母） | >= 0.95 |
| manual_review_rate | 转人工比例 | 下降趋势监控 |
| false_authentic_rate | 真品被误判为假 | <= 0.01（严控误杀） |
| false_counterfeit_rate | 仿品被放过 | <= 0.02 |
| evidence_chain_rate | 结论带证据链的比例 | = 1.00（硬约束） |

CLI：`inspection-agent eval --min-accuracy 0.8`，不达标返回退出码 2，可直接卡 CI。

## 10. 演进路线

| 阶段 | 内容 |
| --- | --- |
| 已完成 | DSL + DAG 编排 + 融合 + OOD + RAG + HITL + 评测 + 接口层 |
| 下一步 | 复核工作台前端（Vue3/TS/Vite）、容器化与 K8s、CI/CD、MCP 工具层 |
| 长期 | Milvus/ES 替换内存检索、MySQL 持久化队列与审计、模型权重热更新与 A/B |
