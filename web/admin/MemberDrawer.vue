<script setup lang="ts">
import { onMounted, ref } from 'vue'
import type { User, Audit } from './types'
import type { MemberActions, Device } from './member'
const { u, actions } = defineProps<{u:User; title:string; date:string; actions:MemberActions; close:()=>void}>()
const limit = ref<number | ''>(u.aiDailyLimit ?? ''), follow = ref(u.aiDailyLimit == null)
const hint = ref(''), saving = ref(false), busy = ref(false)
const devices = ref<Device[]>([]), log = ref<Audit[]>([])
const status = ref('读取中…'), historyStatus = ref('读取中…')
async function save() {
  if (saving.value) return
  if (!follow.value && limit.value === '') { hint.value = '先填次数，或勾选「跟随全局」'; return }
  saving.value = true
  try {
    const value = follow.value ? null : Math.max(0, Math.min(100000, Number(limit.value)))
    hint.value = await actions.save(value)
    limit.value = value ?? ''
  } catch (e) { hint.value = e instanceof Error ? e.message : '保存失败' }
  finally { saving.value = false }
}
async function refresh() {
  try {
    devices.value = await actions.sessions()
    status.value = devices.value.length ? '' : '无活动会话'
  } catch (e) { status.value = '读取失败：' + (e instanceof Error ? e.message : '') }
}
async function revoke(device?: Device) {
  if (busy.value) return
  busy.value = true
  try {
    const result = await actions.revoke(device)
    await refresh()
    status.value = [result, status.value].filter(Boolean).join(' · ')
  } catch (e) { status.value = e instanceof Error ? e.message : '踢出失败' }
  finally { busy.value = false }
}
onMounted(async () => {
  busy.value = true
  refresh().finally(() => { busy.value = false })
  try {
    log.value = await actions.audit()
    historyStatus.value = log.value.length ? '' : '暂无记录'
  } catch { historyStatus.value = '读取失败' }
})
</script>
<template>
  <div class="ac-drawer">
    <div class="dhead">
      <div class="nm">{{ title }}
        <span :class="['badge', u.role==='admin'?'adm':'mem']">{{ u.role==='admin'?'管理员':'成员' }}</span>
        <span :class="['badge', u.status==='disabled'?'dis':'act']">{{ u.status==='disabled'?'已停用':'正常' }}</span>
      </div>
      <div class="dmeta">@{{ u.name }} · id {{ u.id.slice(0,8) }}… · 笔记 {{ u.noteCount || 0 }} 篇 · 加入于 {{ date }}</div>
    </div>
    <div class="ac-dsec">
      <h4>AI 每日上限 <span class="dim" style="font-weight:400">全局默认见 设置中心 · AI 服务；此处可按用户覆盖</span></h4>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <input id="dAiLimit" v-model="limit" :disabled="follow || saving" aria-label="AI 每日上限" type="number" min="0" max="100000" class="modal-input" style="width:120px" placeholder="跟随全局" @input="hint=''">
        <label style="display:flex;gap:4px;align-items:center;font-size:12px;color:var(--text-2)"><input id="dAiFollow" v-model="follow" :disabled="saving" type="checkbox" @change="limit=''; hint=''"> 跟随全局</label>
        <button id="dAiLimitSave" class="ghost-btn sm" :disabled="saving" @click="save">保存</button>
        <span id="dAiLimitHint" class="dim" role="status" style="font-size:var(--fs-meta)">{{ hint || (follow?'按全局默认执行':limit===0?'该用户不限次数':'该用户单独限额') }}</span>
      </div>
    </div>
    <div class="ac-dsec">
      <h4>活跃会话 <button id="dOff" class="ghost-btn sm" :disabled="busy" @click="revoke()">全部下线</button></h4>
      <div id="dSess">
        <div v-if="status" class="dim" role="status">{{ status }}</div>
        <div v-for="s in devices" :key="s.sid" class="ac-srow">
          <span class="m"><span class="l1">{{ s.ua || '未知设备' }}</span><span class="l2">{{ s.ip }} · 最后活跃 {{ actions.when(s.lastUsedAt) }}</span></span>
          <button class="ghost-btn sm" :data-sid="s.sid" :disabled="busy" @click="revoke(s)">踢出</button>
        </div>
      </div>
    </div>
    <div class="ac-dsec">
      <h4>操作历史（审计摘录）</h4>
      <div id="dAudit">
        <div v-if="historyStatus" class="dim">{{ historyStatus }}</div>
        <div v-for="a in log" :key="a.id" class="logrow"><span class="t num">{{ actions.when(a.ts) }}</span><span class="a">{{ a.action }}</span><span class="d">{{ a.actor }}：{{ a.detail }}</span></div>
      </div>
    </div>
    <div class="ac-dfoot" style="padding:0 18px 16px"><button id="dClose" class="ghost-btn" data-initial @click="close">关闭</button></div>
  </div>
</template>
