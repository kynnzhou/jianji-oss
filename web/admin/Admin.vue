<script setup lang="ts">
import { useTemplateRef } from 'vue'
import Users from './Users.vue'
import Invites from './Invites.vue'
import AuditLog from './AuditLog.vue'
import { useList } from './useList'
import type { Bridge, User } from './types'

const { bridge } = defineProps<{ bridge: Bridge }>()
const { rows: users, busy, error, load } = useList<User>('用户加载失败')
const invites = useTemplateRef('invites')
const audit = useTemplateRef('audit')
function loadUsers() {
  return load(async () => ({ items: (await bridge.get<{ users: User[] }>('/api/users')).users }))
}
defineExpose({
  loadUsers, users: () => users.value,
  loadInvites: () => invites.value?.refresh(),
  loadAudit: () => audit.value?.refresh(),
})
</script>

<template>
  <Teleport to="#viewUsers">
    <Users :bridge :users :busy :error @retry="loadUsers" />
  </Teleport>
  <Teleport to="#viewInvites"><Invites ref="invites" :bridge /></Teleport>
  <Teleport to="#viewAudit"><AuditLog ref="audit" :bridge :users :busy-users="busy" /></Teleport>
</template>
