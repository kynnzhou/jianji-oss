<script setup lang="ts">
import { ref, watch } from 'vue'
import JjButton from '../ui/JjButton.vue'
import JjSelect from '../ui/JjSelect.vue'
import JjState from '../ui/JjState.vue'
import type { Audit, Bridge, User } from './types'
import { useList } from './useList'

const { bridge, users, busyUsers } = defineProps<{ bridge: Bridge; users: User[]; busyUsers: boolean }>()
const action = ref('')
const target = ref('')
const { rows, before, busy, error, load } = useList<Audit>('审计加载失败')
function refresh(more = false) {
  const filter = action.value
  const query = new URLSearchParams({ limit: '50' })
  if (more) query.set('before', String(before.value))
  if (target.value) query.set('target', target.value)
  return load(async () => {
    const result = await bridge.get<{ items: Audit[]; nextBefore?: number | null }>(`/api/audit?${query}`)
    // 后端只按目标筛选；即使当前页没有匹配的动作，也必须保留翻页游标。
    if (filter) result.items = result.items.filter(row => row.action === filter)
    return result
  }, more)
}
watch([action, target], () => refresh())
watch(() => busyUsers, loading => {
  if (!loading && target.value && !users.some(u => u.id === target.value)) target.value = ''
})
defineExpose({ refresh })
</script>

<template>
  <div class="ac-toolbar">
    <JjSelect id="aAction" v-model="action" label="动作">
      <option value="">动作：全部</option><option v-for="item in bridge.auditActions" :key="item">{{ item }}</option>
    </JjSelect>
    <JjSelect id="aTarget" v-model="target" label="目标">
      <option value="">目标：全部</option><option v-for="u in users" :key="u.id" :value="u.id">{{ u.name }}</option>
    </JjSelect>
    <span class="ac-sp"></span>
    <JjButton id="btnAuditMore" :hidden="!before || !!error" :disabled="busy" @click="refresh(true)">
      {{ busy ? '读取中…' : '加载更多 ↓' }}
    </JjButton>
  </div>
  <div id="aRows" class="ac-audit" :aria-busy="busy">
    <div v-for="a in rows" :key="a.id" class="logrow">
      <span class="t num">{{ bridge.fmtAuditTime(a.ts) }}</span>
      <span class="a">{{ a.action }}</span>
      <span class="d">{{ a.actor || '' }}：{{ a.detail || '' }}<span v-if="a.ip" class="dim"> @ {{ a.ip }}</span></span>
    </div>
    <JjState v-if="!rows.length || error" :busy :error :empty="before ? '本页没有匹配的记录，可加载更多' : '暂无记录'" @retry="refresh(!!before)" />
  </div>
</template>
