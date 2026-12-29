<script setup lang="ts">
import { computed } from "vue";

const props = defineProps<{
  summary: Record<string, number>;
  pending: number;
}>();

const stats = computed(() => [
  { label: "待复核", value: props.summary.pending ?? 0, tone: "warn" },
  { label: "已认领", value: props.summary.claimed ?? 0, tone: "info" },
  { label: "已结案", value: props.summary.resolved ?? 0, tone: "ok" },
  { label: "已退回", value: props.summary.rejected ?? 0, tone: "muted" },
  { label: "队列总数", value: props.summary.total ?? 0, tone: "muted" },
]);
</script>

<template>
  <section class="status-bar">
    <div v-for="s in stats" :key="s.label" class="stat" :class="s.tone">
      <span class="value">{{ s.value }}</span>
      <span class="label">{{ s.label }}</span>
    </div>
  </section>
</template>

<style scoped>
.status-bar {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 10px;
  margin-top: 16px;
}

.stat {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  border-left-width: 3px;
}

.stat .value {
  font-size: 20px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}

.stat .label {
  font-size: 12px;
  color: var(--muted);
}

.stat.warn {
  border-left-color: var(--warn);
}

.stat.info {
  border-left-color: var(--accent);
}

.stat.ok {
  border-left-color: var(--ok);
}
</style>
