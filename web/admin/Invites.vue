<script setup lang="ts">
import JjButton from '../ui/JjButton.vue'
import JjIconButton from '../ui/JjIconButton.vue'
import JjState from '../ui/JjState.vue'
import type { Bridge, Invite } from './types'
import { useList } from './useList'
const { bridge } = defineProps<{ bridge: Bridge }>()
const { rows, busy, error, load } = useList<Invite>('邀请加载失败')
function refresh() {
  return load(() => bridge.get<{ items: Invite[] }>('/api/invitations'))
}
defineExpose({ refresh })
</script>

<template>
  <div class="ac-toolbar">
    <span class="ac-hint">受邀人打开链接即进入注册页；一次性、可撤销、到期自动失效。</span>
    <span class="ac-sp"></span>
    <JjButton id="btnNewInvite2" icon="mail" primary @click="bridge.newInvite()">生成邀请链接</JjButton>
  </div>
  <table class="ac-grid" aria-label="邀请">
    <thead><tr><th>备注</th><th>链接</th><th>有效期</th><th>状态</th><th>使用者</th><th aria-label="操作"></th></tr></thead>
    <tbody id="iRows" :aria-busy="busy">
      <tr v-for="i in rows" :key="i.id">
        <td>{{ i.name }}</td>
        <td class="dim mono" style="font-size:var(--fs-meta)">/index.html?invite={{ i.token?.slice(0, 8) }}…</td>
        <td class="num dim">{{ bridge.fmtDate(i.expiresAt) }} 到期</td>
        <td>
          <span v-if="i.state === 'used'" class="badge act">已使用</span>
          <span v-else-if="i.state === 'expired'" class="badge dis">已过期</span>
          <span v-else class="badge mem">待用</span>
        </td>
        <td class="dim">{{ i.state === 'used' ? '已注册' : '—' }}</td>
        <td><div class="rowacts">
          <template v-if="i.state === 'active'">
            <JjIconButton v-if="i.token" data-a="copy" title="复制链接" icon="copy" @click="bridge.copyInvite(i.token)" />
            <JjIconButton data-a="rev" :data-id="i.id" title="撤销" icon="x" danger @click="bridge.revokeInvite(i.id)" />
          </template>
        </div></td>
      </tr>
      <tr v-if="!rows.length"><td colspan="6"><JjState :busy :error empty="还没有邀请链接" @retry="refresh" /></td></tr>
    </tbody>
  </table>
</template>
