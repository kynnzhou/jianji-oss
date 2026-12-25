<script setup lang="ts">
import { onMounted, onUnmounted, watch } from 'vue'
import JjIcon from '../ui/JjIcon.vue'
const props = defineProps<{active: string}>()
function revealTab() {
  const button = document.getElementById('tab-' + props.active)
  if (button?.offsetWidth) button.scrollIntoView({block:'nearest', inline:'nearest'})
}
watch(() => props.active, revealTab, {flush:'post'})
onMounted(() => window.addEventListener('resize', revealTab))
onUnmounted(() => window.removeEventListener('resize', revealTab))
const tabs = [
  ['security','lock','账号与安全'], ['ai','bot','AI 与智能服务'], ['data','cloud','数据与存储'],
  ['dev','key','开发者工具'], ['about','sync','关于与更新'],
] as const
function move(event: KeyboardEvent, index: number) {
  const next = { ArrowLeft: index-1, ArrowRight: index+1, ArrowUp: index-1, ArrowDown: index+1,
    Home: 0, End: tabs.length-1 }[event.key]
  if (next == null || event.isComposing) return
  event.preventDefault()
  const btn = (event.currentTarget as HTMLElement).parentElement!.children[(next+tabs.length)%tabs.length] as HTMLElement
  btn.focus(); btn.click()
}
</script>
<template>
  <button v-for="([id,icon,label], i) in tabs" :key="id" class="settings-nav-item ac-tab" :class="{on:active===id}"
    :id="'tab-'+id" :data-ac="id" role="tab" :aria-controls="'ac'+id.charAt(0).toUpperCase()+id.slice(1)"
    :aria-selected="active===id" :tabindex="active===id ? 0 : -1" @keydown="move($event,i)">
    <JjIcon :name="icon"/><span>{{ label }}</span>
  </button>
</template>
