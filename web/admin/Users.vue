<script setup lang="ts">
import { computed, ref } from 'vue'
import JjButton from '../ui/JjButton.vue'
import JjSelect from '../ui/JjSelect.vue'
import JjState from '../ui/JjState.vue'
import UserActions from './UserActions.vue'
import type { Bridge, User } from './types'

const { bridge, users, busy, error } = defineProps<{
  bridge: Bridge; users: User[]; busy: boolean; error: string
}>()
defineEmits<{ retry: [] }>()
const search = ref('')
const role = ref('')
const status = ref('')
const canDemote = computed(() => users.filter(u => u.role === 'admin' && (u.status || 'active') === 'active').length > 1)
const matches = computed(() => {
  const q = search.value.trim().toLowerCase()
  return users.filter(u =>
    (!q || u.name.toLowerCase().includes(q) || u.displayName?.toLowerCase().includes(q)) &&
    (!role.value || u.role === role.value) && (!status.value || (u.status || 'active') === status.value))
})
</script>

<template>
  <div class="ac-toolbar">
    <input id="uSearch" v-model="search" class="ac-inp grow" aria-label="搜索用户名" placeholder="搜索用户名…">
    <JjSelect id="uRole" v-model="role" label="角色">
      <option value="">角色：全部</option><option value="admin">管理员</option><option value="user">成员</option>
    </JjSelect>
    <JjSelect id="uStatus" v-model="status" label="状态">
      <option value="">状态：全部</option><option value="active">正常</option><option value="disabled">已停用</option>
    </JjSelect>
    <JjButton id="btnNewUser" icon="plus" @click="bridge.newUser()">新建用户</JjButton>
    <JjButton id="btnNewInvite" icon="mail" primary @click="bridge.newInvite()">生成邀请链接</JjButton>
  </div>
  <table class="ac-grid" aria-label="用户">
    <thead><tr><th>用户</th><th>角色</th><th>状态</th><th>笔记</th><th>最后活跃</th><th>加入</th><th aria-label="操作"></th></tr></thead>
    <tbody id="uRows" :aria-busy="busy">
      <tr v-for="u in matches" :key="u.id" :data-id="u.id" :class="{ dim: u.status === 'disabled' }">
        <td>
          <b>{{ bridge.displayNameOf(u) }}</b>
          <span v-if="u.displayName?.trim()" class="dim"> @{{ u.name }}</span>
          <span v-if="u.id === bridge.me.id" class="badge cur">当前</span>
        </td>
        <td><span v-if="u.role === 'admin'" class="badge adm">管理员</span><span v-else class="badge mem">成员</span></td>
        <td><span v-if="u.status === 'disabled'" class="badge dis">已停用</span><span v-else class="badge act">正常</span></td>
        <td class="num">{{ u.noteCount ?? '—' }}</td>
        <td class="num dim">{{ bridge.fmtWhen(u.lastLoginAt) }}</td>
        <td class="num dim">{{ bridge.fmtDate(u.createdAt) }}</td>
        <td><UserActions :user="u" :bridge :can-demote="canDemote" /></td>
      </tr>
      <tr v-if="!matches.length"><td colspan="7">
        <JjState :busy :error empty="没有匹配的用户" @retry="$emit('retry')" />
      </td></tr>
    </tbody>
  </table>
  <div id="uPager" class="ac-pager"><template v-if="!busy && !error">共 {{ users.length }} 人</template></div>
</template>
