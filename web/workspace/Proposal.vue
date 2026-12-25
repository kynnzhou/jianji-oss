<script setup lang="ts">
import { computed, ref } from 'vue'
const props = defineProps<{
  reply: string; actions: {label:string; icon:string}[]
  apply: (indexes:number[]) => Promise<{batchId:string; applied:number}>
  undo: (batchId:string) => Promise<string>; reload: () => Promise<void>
}>()
const chosen = ref(props.actions.map(() => true))
const selected = computed(() => chosen.value.flatMap((yes,i) => yes ? [i] : []))
const busy = ref(false), batch = ref(''), done = ref(''), hint = ref('执行后可整批撤销')
async function commit() {
  if (busy.value || !selected.value.length) return
  busy.value = true
  try {
    if (batch.value) done.value = await props.undo(batch.value)
    else {
      hint.value = '执行中…'
      const d = await props.apply(selected.value)
      batch.value = d.batchId
      hint.value = `已执行 ${d.applied} 项 · 可整批撤销`
    }
    try { await props.reload() }
    catch {
      const failure = ' 笔记列表刷新失败，请重试同步。'
      if (done.value) done.value += failure
      else hint.value += failure
    }
  } catch (e) { hint.value = e instanceof Error ? e.message : '操作失败' }
  finally { busy.value = false }
}
</script>
<template>
  <div class="msg-bubble agent-bubble">
    <div v-if="done" class="agent-card"><div class="agent-card-h" role="status">{{ done }}</div></div>
    <template v-else>
      <div v-if="reply" class="agent-reply">{{ reply }}</div>
      <template v-else-if="!actions.length">这次没有可执行的操作建议。</template>
      <div v-if="actions.length" class="agent-card" :class="{applied:!!batch}">
        <div class="agent-card-h"><svg class="ic"><use href="#i-bot"/></svg>操作提案 · {{ actions.length }} 项</div>
        <label v-for="(a,i) in actions" :key="i" class="agent-act" :class="{done:batch && chosen[i]}">
          <input v-model="chosen[i]" type="checkbox" :data-idx="i" :disabled="busy || !!batch">
          <svg class="op-ic"><use :href="'#'+a.icon"/></svg><span>{{ a.label }}</span>
        </label>
        <div class="agent-f">
          <button v-if="batch" class="ghost-btn sm" :disabled="busy" @click="commit"><svg class="ic ic-in" style="width:13px;height:13px"><use href="#i-sync"/></svg> 撤销整批</button>
          <template v-else>
            <button class="ghost-btn sm primary" :disabled="busy || !selected.length" @click="commit">{{ selected.length ? `执行所选（${selected.length} 项）` : '请先勾选操作' }}</button>
            <button class="ghost-btn sm" :disabled="busy" @click="done='已忽略这批操作建议。'">忽略</button>
          </template>
          <span class="hint" role="status">{{ hint }}</span>
        </div>
      </div>
    </template>
  </div>
</template>
