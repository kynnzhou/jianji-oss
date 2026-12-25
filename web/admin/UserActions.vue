<script setup lang="ts">
import { ref } from 'vue'
import JjIconButton from '../ui/JjIconButton.vue'
import type { Bridge, User } from './types'
const { bridge, user, canDemote } = defineProps<{ bridge: Bridge; user: User; canDemote: boolean }>()
const pending = ref(false)
async function run(action: string) {
  if (pending.value) return
  pending.value = true
  try { await bridge.userAction(user, action) } finally { pending.value = false }
}
</script>

<template>
  <div class="rowacts" :aria-busy="pending">
    <JjIconButton data-a="detail" title="详情" icon="eye" @click="run('detail')" />
    <JjIconButton data-a="rename" title="改登录名" icon="edit" @click="run('rename')" />
    <JjIconButton data-a="display" title="改显示名" icon="tag" @click="run('display')" />
    <template v-if="user.id !== bridge.me.id">
      <JjIconButton data-a="reset" title="重置密码" icon="key" @click="run('reset')" />
      <JjIconButton v-if="user.aiEnabled === false" data-a="ai-on" title="开通 AI" icon="sparkles" @click="run('ai-on')" />
      <JjIconButton v-else data-a="ai-off" title="停用 AI" icon="sparkles-off" @click="run('ai-off')" />
      <template v-if="user.role !== 'admin'">
        <JjIconButton data-a="promote" title="升为管理员" icon="up" @click="run('promote')" />
        <JjIconButton v-if="user.status === 'disabled'" data-a="enable" :title="bridge.statusTitle.enable" icon="play" @click="run('enable')" />
        <JjIconButton v-else data-a="disable" :title="bridge.statusTitle.disable" icon="pause" @click="run('disable')" />
        <JjIconButton data-a="del" title="删除" icon="trash" danger @click="run('del')" />
      </template>
      <JjIconButton v-else-if="canDemote" data-a="demote" title="降为成员" icon="down" @click="run('demote')" />
    </template>
  </div>
</template>
