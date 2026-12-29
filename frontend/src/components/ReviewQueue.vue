<script setup lang="ts">
import type { ReviewItem } from "../api/types";

defineProps<{
  items: ReviewItem[];
  selectedId: string | null;
}>();

const emit = defineEmits<{ select: [item: ReviewItem] }>();

const RISK_TEXT: Record<string, string> = {
  high: "高风险",
  medium: "中风险",
  low: "低风险",
};

const STATUS_TEXT: Record<string, string> = {
  pending: "待复核",
  claimed: "已认领",
  resolved: "已结案",
  rejected: "已退回",
};
</script>

<template>
  <section class="panel queue">
    <h2>复核队列 <span class="muted">({{ items.length }})</span></h2>
    <p v-if="!items.length" class="muted">当前筛选条件下没有任务。</p>
    <ul v-else>
      <li
        v-for="item in items"
        :key="item.review_id"
        :class="{ active: item.review_id === selectedId }"
        @click="emit('select', item)"
      >
        <div class="row">
          <span class="mono id">{{ item.review_id }}</span>
          <span class="chip" :class="item.status">{{ STATUS_TEXT[item.status] }}</span>
        </div>
        <div class="row">
          <span class="item-id">{{ item.item_id }}</span>
          <span class="chip risk" :class="item.risk_level">{{ RISK_TEXT[item.risk_level] }}</span>
        </div>
        <div class="prob">
          <div class="prob-bar">
            <span :style="{ width: `${Math.round(item.fused_probability * 100)}%` }" />
          </div>
          <span class="mono muted">
            伪造概率 {{ (item.fused_probability * 100).toFixed(1) }}%
          </span>
        </div>
        <p v-if="item.review_reasons.length" class="reason">
          {{ item.review_reasons[0] }}
        </p>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.queue {
  max-height: calc(100vh - 220px);
  overflow-y: auto;
}

.queue ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.queue li {
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--panel-2);
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.queue li:hover {
  border-color: var(--accent);
  transform: translateX(2px);
}

.queue li.active {
  border-color: var(--accent);
  background: rgb(91 156 248 / 10%);
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.item-id {
  font-size: 13px;
  font-weight: 600;
}

.chip {
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid var(--border);
  color: var(--muted);
  white-space: nowrap;
}

.chip.pending {
  color: var(--warn);
  border-color: rgb(210 153 34 / 45%);
  background: rgb(210 153 34 / 12%);
}

.chip.claimed {
  color: var(--accent);
  border-color: rgb(91 156 248 / 45%);
  background: rgb(91 156 248 / 12%);
}

.chip.resolved {
  color: var(--ok);
  border-color: rgb(63 185 80 / 45%);
  background: rgb(63 185 80 / 12%);
}

.chip.rejected {
  color: var(--muted);
}

.chip.risk.high {
  color: var(--danger);
  border-color: rgb(248 81 73 / 45%);
}

.chip.risk.medium {
  color: var(--warn);
  border-color: rgb(210 153 34 / 45%);
}

.prob {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.prob-bar {
  flex: 1;
  height: 5px;
  border-radius: 999px;
  background: var(--border);
  overflow: hidden;
}

.prob-bar span {
  display: block;
  height: 100%;
  background: linear-gradient(90deg, var(--ok), var(--warn) 60%, var(--danger));
}

.reason {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
