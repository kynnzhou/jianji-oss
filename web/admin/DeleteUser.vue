<script setup lang="ts">
import type { User } from './types'
const props = defineProps<{ u: User; dests: User[]; remove: (dest: string | null) => Promise<void>; close: () => void }>()
import { ref, nextTick } from 'vue'
const purge = ref(false), dest = ref(props.dests[0]?.id || ''), name = ref(''), error = ref(''), pending = ref(false)
const input = ref<HTMLInputElement>()
function choose(value: boolean) {
  if (pending.value) return
  purge.value = value; name.value = ''; error.value = ''
  if (value) nextTick(() => input.value?.focus())
}
async function confirm() {
  if (pending.value) return
  if (purge.value && name.value.trim() !== props.u.name) { error.value = '请准确键入用户名以确认'; return }
  if (!purge.value && !dest.value) { error.value = '请选择接收用户'; return }
  pending.value = true
  try { await props.remove(purge.value ? null : dest.value); props.close() }
  catch (e) { error.value = e instanceof Error ? e.message : '删除失败' }
  finally { pending.value = false }
}
</script>
<template>
<div class="ac-dlg"><h3>删除用户「{{ u.name }}」</h3>
<p class="info">该账号名下有 <b class="num">{{ u.noteCount || 0 }} 篇笔记</b>。删除前必须决定内容去向——令牌与个人配置一律清除，不可转移。</p>
<label class="ac-opt" id="optT" :class="{on:!purge}" role="radio" tabindex="0" :aria-checked="!purge" @click="choose(false)" @keydown.enter.space.prevent="choose(false)"><span class="rd"></span><span><b>转移给其他用户</b><span>笔记、笔记本、历史、分享、附件随归属改挂接收人</span></span></label>
<select class="ac-inp" id="dlgDest" v-model="dest" aria-label="接收用户" :disabled="purge"><option v-for="d in dests" :key="d.id" :value="d.id">{{ d.name }}（{{ d.noteCount || 0 }} 篇）</option></select>
<label class="ac-opt" id="optP" :class="{on:purge}" role="radio" tabindex="0" :aria-checked="purge" @click="choose(true)" @keydown.enter.space.prevent="choose(true)"><span class="rd"></span><span><b class="warn-red">彻底清除全部内容</b><span>笔记与附件即刻删除，不可恢复；需键入用户名确认</span></span></label>
<input class="ac-inp ac-inp2" id="dlgConfirm" ref="input" v-show="purge" v-model="name" style="margin-left:0;width:100%" :placeholder="`键入「${u.name}」以确认`">
<p v-if="error" class="warn-red" role="alert">{{ error }}</p>
<div class="ac-dfoot"><button class="ghost-btn" id="dlgNo" @click="close">取消</button>
<button class="ghost-btn danger" id="dlgOk" :disabled="pending" @click="confirm">确认删除</button></div></div>
</template>
