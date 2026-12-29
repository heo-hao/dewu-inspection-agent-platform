<script setup lang="ts">
import { computed, ref, watch } from "vue";

import type { ReviewItem } from "../api/types";

const props = defineProps<{ item: ReviewItem }>();

const emit = defineEmits<{
  claim: [reviewId: string];
  resolve: [payload: { reviewId: string; decision: "authentic" | "counterfeit"; note: string }];
  reject: [payload: { reviewId: string; note: string }];
}>();

const note = ref("");
const busy = ref(false);
const noteError = ref("");

const canDecide = computed(() => props.item.status !== "resolved");
const pct = computed(() => (props.item.fused_probability * 100).toFixed(1));

const DECISION_TEXT: Record<string, string> = {
  authentic: "正品",
  counterfeit: "仿品",
  manual_review: "人工复核",
};

watch(
  () => props.item.review_id,
  () => {
    note.value = props.item.reviewer_note ?? "";
    noteError.value = "";
  },
);

function requireNote(): boolean {
  if (!note.value.trim()) {
    noteError.value = "必须填写裁决理由（用于审计留痕）";
    return false;
  }
  noteError.value = "";
  return true;
}

async function act(fn: () => void | Promise<void>): Promise<void> {
  busy.value = true;
  try {
    await fn();
  } finally {
    busy.value = false;
  }
}

function onClaim(): void {
  void act(() => emit("claim", props.item.review_id));
}

function onResolve(decision: "authentic" | "counterfeit"): void {
  if (!requireNote()) return;
  void act(() => emit("resolve", { reviewId: props.item.review_id, decision, note: note.value }));
}

function onReject(): void {
  if (!requireNote()) return;
  void act(() => emit("reject", { reviewId: props.item.review_id, note: note.value }));
}
</script>

<template>
  <section class="panel detail">
    <header class="head">
      <div>
        <h2 class="mono">{{ item.review_id }}</h2>
        <p class="muted mono">
          商品 {{ item.item_id }} · 请求 {{ item.request_id }} · 创建 {{ item.created_at.slice(0, 19).replace("T", " ") }}
        </p>
      </div>
      <div class="metrics">
        <div class="metric">
          <span class="v">{{ pct }}%</span>
          <span class="k">融合伪造概率</span>
        </div>
        <div class="metric">
          <span class="v">{{ item.evidence_ids.length }}</span>
          <span class="k">证据条目</span>
        </div>
        <div class="metric">
          <span class="v">{{ item.citations.length }}</span>
          <span class="k">检索引用</span>
        </div>
      </div>
    </header>

    <div v-if="item.status === 'resolved'" class="banner ok">
      已由 {{ item.claimed_by }} 裁决为
      <strong>{{ item.reviewer_decision ? DECISION_TEXT[item.reviewer_decision] : "—" }}</strong>
    </div>

    <div v-if="item.review_reasons.length" class="block">
      <h3>转人工原因</h3>
      <ul class="reasons">
        <li v-for="(reason, idx) in item.review_reasons" :key="idx">{{ reason }}</li>
      </ul>
    </div>

    <div v-if="item.citations.length" class="block">
      <h3>检索引用（知识库召回）</h3>
      <ul class="citations">
        <li v-for="c in item.citations" :key="c.doc_id">
          <div class="row">
            <strong>{{ c.title }}</strong>
            <span class="mono muted">score {{ c.score.toFixed(2) }}</span>
          </div>
          <p class="muted snippet">{{ c.snippet }}</p>
        </li>
      </ul>
    </div>

    <div class="block">
      <h3>证据链</h3>
      <div class="ev-grid">
        <span v-for="id in item.evidence_ids" :key="id" class="mono ev">{{ id }}</span>
      </div>
    </div>

    <div v-if="canDecide" class="block actions">
      <h3>复核操作</h3>
      <label class="note-field">
        <span class="muted">裁决理由（必填，写入审计）</span>
        <textarea
          v-model="note"
          placeholder="例：中底走线针距明显不均，Logo 轮廓锯齿，判定仿品。"
        />
      </label>
      <p v-if="noteError" class="note-error">{{ noteError }}</p>
      <div class="btn-row">
        <button v-if="item.status === 'pending'" :disabled="busy" @click="onClaim">
          认领任务
        </button>
        <button class="confirm" :disabled="busy" @click="onResolve('authentic')">
          判定正品
        </button>
        <button class="deny" :disabled="busy" @click="onResolve('counterfeit')">
          判定仿品
        </button>
        <button class="ghost" :disabled="busy" @click="onReject">退回补拍</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.detail {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.head {
  display: flex;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}

.head h2 {
  margin: 0;
  font-size: 16px;
}

.head p {
  margin: 4px 0 0;
  font-size: 12px;
}

.metrics {
  display: flex;
  gap: 22px;
}

.metric {
  display: flex;
  flex-direction: column;
}

.metric .v {
  font-size: 18px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}

.metric .k {
  font-size: 11px;
  color: var(--muted);
}

.banner {
  padding: 10px 14px;
  border-radius: 8px;
  font-size: 13px;
}

.banner.ok {
  background: rgb(63 185 80 / 12%);
  border: 1px solid rgb(63 185 80 / 40%);
  color: #8ce99a;
}

.block h3 {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.7px;
}

.reasons {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.citations {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.citations li {
  padding: 10px 12px;
  border-left: 2px solid var(--accent);
  background: var(--panel-2);
  border-radius: 0 8px 8px 0;
}

.citations .row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
}

.snippet {
  margin: 4px 0 0;
  font-size: 12px;
}

.ev-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.ev {
  padding: 3px 10px;
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 999px;
  color: var(--muted);
}

.note-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.note-error {
  margin: 6px 0 0;
  color: #ffb3ad;
  font-size: 12px;
}

.btn-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 12px;
}
</style>
