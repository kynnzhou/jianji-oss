<script setup lang="ts">
interface Session {sid: string; ua?: string; ip?: string; lastUsedAt?: number; current: boolean}
defineProps<{items: Session[]; status: string; when: (ts?: number) => string}>()
</script>
<template>
  <div v-if="!items.length" class="sess-dim">{{ status || '无活动会话' }}</div>
  <div v-for="s in items" :key="s.sid" class="sess-row">
    <span class="sess-main">{{ s.ua || '未知设备' }}<span v-if="s.ip" class="sess-dim"> · {{ s.ip }}</span></span>
    <span class="sess-dim">{{ when(s.lastUsedAt) }}</span>
    <span v-if="s.current" class="sess-cur">当前</span>
    <button v-else class="ghost-btn sm" :data-sid="s.sid">踢出</button>
  </div>
</template>
