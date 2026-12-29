<script setup lang="ts">
import { computed, onMounted, ref } from "vue";

import * as api from "./api/client";
import type { AuditEntry, ReviewItem, ReviewStatus } from "./api/types";
import ReviewDetail from "./components/ReviewDetail.vue";
import ReviewQueue from "./components/ReviewQueue.vue";
import StatusBar from "./components/StatusBar.vue";

const API_KEY_STORAGE = "inspection.reviewer.apiKey";

const apiKey = ref(localStorage.getItem(API_KEY_STORAGE) ?? "reviewer-local");
const items = ref<ReviewItem[]>([]);
const summary = ref<Record<string, number>>({});
const selected = ref<ReviewItem | null>(null);
const audit = ref<AuditEntry[]>([]);
const loading = ref(false);
const error = ref("");
const statusFilter = ref<ReviewStatus | "all">("all");
const showAudit = ref(false);

const pendingCount = computed(() => summary.value.pending ?? 0);

async function refresh(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    localStorage.setItem(API_KEY_STORAGE, apiKey.value);
    const resp = await api.listReviews(
      apiKey.value,
      statusFilter.value === "all" ? undefined : statusFilter.value,
    );
    items.value = resp.items;
    summary.value = resp.summary;
    if (selected.value) {
      selected.value =
        resp.items.find((i) => i.review_id === selected.value?.review_id) ?? selected.value;
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
    items.value = [];
  } finally {
    loading.value = false;
  }
}

async function loadAudit(): Promise<void> {
  try {
    audit.value = (await api.listAudit(apiKey.value)).entries;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function handleClaim(reviewId: string): Promise<void> {
  await guard(async () => {
    const updated = await api.claimReview(apiKey.value, reviewId);
    selected.value = updated;
    await refresh();
  });
}

async function handleResolve(
  payload: { reviewId: string; decision: "authentic" | "counterfeit"; note: string },
): Promise<void> {
  await guard(async () => {
    selected.value = await api.resolveReview(
      apiKey.value,
      payload.reviewId,
      payload.decision,
      payload.note,
    );
    await refresh();
  });
}

async function handleReject(payload: { reviewId: string; note: string }): Promise<void> {
  await guard(async () => {
    selected.value = await api.rejectReview(apiKey.value, payload.reviewId, payload.note);
    await refresh();
  });
}

async function guard(fn: () => Promise<void>): Promise<void> {
  error.value = "";
  try {
    await fn();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

function toggleAudit(): void {
  showAudit.value = !showAudit.value;
  if (showAudit.value) void loadAudit();
}

onMounted(() => void refresh());
</script>

<template>
  <div class="app">
    <header class="topbar">
      <div class="brand">
        <span class="dot" />
        <div>
          <h1>查验鉴别复核工作台</h1>
          <p class="muted mono">dewu-inspection-agent-platform · v0.1.0</p>
        </div>
      </div>
      <div class="controls">
        <label class="key-field">
          <span class="muted">API Key</span>
          <input v-model="apiKey" class="mono" spellcheck="false" />
        </label>
        <select v-model="statusFilter" @change="refresh">
          <option value="all">全部状态</option>
          <option value="pending">待复核</option>
          <option value="claimed">已认领</option>
          <option value="resolved">已结案</option>
          <option value="rejected">已退回</option>
        </select>
        <button :disabled="loading" @click="refresh">{{ loading ? "刷新中…" : "刷新" }}</button>
        <button class="ghost" @click="toggleAudit">
          {{ showAudit ? "隐藏审计" : "审计日志" }}
        </button>
      </div>
    </header>

    <StatusBar :summary="summary" :pending="pendingCount" />

    <p v-if="error" class="error">⚠ {{ error }}</p>

    <main class="layout">
      <ReviewQueue
        :items="items"
        :selected-id="selected?.review_id ?? null"
        @select="selected = $event"
      />
      <ReviewDetail
        v-if="selected && !showAudit"
        :item="selected"
        @claim="handleClaim"
        @resolve="handleResolve"
        @reject="handleReject"
      />
      <section v-else-if="showAudit" class="panel audit">
        <h2>审计日志</h2>
        <p v-if="!audit.length" class="muted">暂无审计记录。</p>
        <ul v-else>
          <li v-for="(entry, idx) in audit" :key="idx">
            <span class="mono muted">{{ entry.at.slice(11, 19) }}</span>
            <span class="tag">{{ entry.actor }}</span>
            <strong>{{ entry.action }}</strong>
            <span class="mono muted">{{ entry.review_id }}</span>
            <span v-if="entry.detail" class="muted">— {{ entry.detail }}</span>
          </li>
        </ul>
      </section>
      <section v-else class="panel empty">
        <h2>请选择一条复核任务</h2>
        <p class="muted">
          左侧列表显示转人工复核的商品结论。认领后可查看证据链与检索引用，
          并给出「正品 / 仿品」裁决或退回补拍。
        </p>
      </section>
    </main>
  </div>
</template>

<style scoped>
.app {
  min-height: 100vh;
  padding: 20px 28px 40px;
  max-width: 1480px;
  margin: 0 auto;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border);
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
}

.brand h1 {
  margin: 0;
  font-size: 17px;
  letter-spacing: 0.2px;
}

.brand p {
  margin: 2px 0 0;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 4px rgb(91 156 248 / 15%);
}

.controls {
  display: flex;
  align-items: flex-end;
  gap: 10px;
}

.key-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 180px;
}

.key-field span {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.6px;
}

.controls select {
  width: 128px;
}

.error {
  margin: 14px 0 0;
  padding: 10px 14px;
  border-radius: var(--radius);
  border: 1px solid rgb(248 81 73 / 45%);
  background: rgb(248 81 73 / 10%);
  color: #ffb3ad;
}

.layout {
  display: grid;
  grid-template-columns: minmax(320px, 1fr) minmax(460px, 1.6fr);
  gap: 18px;
  margin-top: 18px;
  align-items: start;
}

.panel {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px 20px;
}

.panel h2 {
  margin: 0 0 10px;
  font-size: 15px;
}

.empty {
  text-align: left;
}

.audit ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.audit li {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  background: var(--panel-2);
  border-radius: 8px;
}

.tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgb(91 156 248 / 18%);
  color: var(--accent);
}

@media (max-width: 1080px) {
  .layout {
    grid-template-columns: 1fr;
  }
}
</style>
