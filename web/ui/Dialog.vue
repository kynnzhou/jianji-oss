<script setup lang="ts">
import { ref } from 'vue'
import type { DialogOptions } from './dialog'
const { opts, admin, uid, finish } = defineProps<{
  opts: DialogOptions; admin: boolean; uid: string; finish: (v: string[] | true | null) => void
}>()
const error = ref('')
const form = ref<HTMLElement>()
function field(i: number, type?: string) {
  return admin ? (type === 'textarea' ? 'dlgReason' : 'dlgInp') : `${uid}Field${i}`
}
function submit() {
  const values = [...form.value!.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>('input,select,textarea')].map(el => el.value)
  error.value = opts.validate?.(values) || ''
  if (!error.value) finish(values.length ? values : true)
}
function enter(e: KeyboardEvent) {
  if (e.isComposing || !(e.target instanceof HTMLInputElement ||
      (e.target instanceof HTMLTextAreaElement && (e.ctrlKey || e.metaKey)))) return
  e.preventDefault(); e.stopPropagation(); submit()
}
</script>
<template>
  <div ref="form" :class="admin ? 'ac-dlg' : 'modal ui-dlg'" @keydown.enter="enter">
    <span v-if="opts.danger && !admin" class="ui-dlg-warn"><svg class="ic" style="width:18px;height:18px" viewBox="0 0 24 24"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg></span>
    <h3><svg v-if="opts.icon" class="ic" style="width:16px;height:16px;vertical-align:-3px"><use :href="'#'+opts.icon"/></svg>{{ opts.title || '确认' }}</h3>
    <p v-if="opts.message" :class="admin ? 'info' : 'ui-dlg-msg'" style="white-space:pre-line">{{ opts.message }}</p>
    <div :id="uid+'Body'" :class="{ 'ui-dlg-body': !admin }">
      <template v-for="(f,i) in opts.inputs" :key="i">
        <label v-if="f.label" class="modal-label" :for="field(i,f.type)">{{ f.label }}</label>
        <select v-if="f.options" :id="field(i)" class="modal-input sel" :data-initial="i ? null : ''" :aria-label="f.label || opts.title">
          <option v-for="o in f.options" :key="o.value" :value="String(o.value)" :selected="String(o.value) === String(f.value)">{{ o.label }}</option>
        </select>
        <textarea v-else-if="f.type==='textarea'" :id="field(i,f.type)" class="ac-inp2" rows="2" maxlength="200" data-initial />
        <input v-else :id="field(i)" :type="f.type || 'text'" :placeholder="f.placeholder" :value="f.value" :autocomplete="f.autocomplete || 'off'"
          :class="admin ? 'ac-inp ac-inp2' : 'modal-input'" :style="admin ? {marginLeft:0,width:'100%'} : undefined"
          :aria-label="f.label || f.placeholder || opts.title" :data-initial="i ? null : ''">
      </template>
    </div>
    <div v-if="!admin || error" :id="uid+'Err'" class="ui-dlg-err" role="alert">{{ error }}</div>
    <div :class="admin ? 'ac-dfoot' : 'modal-actions'">
      <button v-for="(a,i) in opts.actions" :key="i" :id="admin ? (a.cancel ? 'dlgNo' : 'dlgOk') : undefined" :data-ui-act="i"
        class="ghost-btn" :class="{danger:a.danger,primary:a.primary}" @click="a.cancel ? finish(null) : submit()">
        <svg v-if="a.icon" class="ic"><use :href="'#'+a.icon"/></svg>{{ a.text }}
      </button>
    </div>
  </div>
</template>
