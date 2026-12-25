<script setup lang="ts">
import { ref } from 'vue'
interface Tag {tag:string; count:number; depth:number; virtual:boolean}
const props = defineProps<{
  rows: Tag[]; active: string | null; hue: (tag:string)=>number
  select: (tag:string)=>void; rename: (tag:string, value:string)=>void
}>()
const editing = ref('')
function focus(input: HTMLInputElement) { input.focus(); input.select() }
const vFocus = { mounted: focus }
function finish(e: Event, tag: string, cancel = false) {
  if (editing.value !== tag || (e instanceof KeyboardEvent && e.isComposing)) return
  editing.value = ''
  const value = (e.target as HTMLInputElement).value.trim()
  if (!cancel && value && value !== tag) props.rename(tag, value)
  else (e.target as HTMLInputElement).parentElement?.focus()
}
</script>
<template>
  <div v-if="!rows.length" class="tags-empty">暂无标签，在笔记中添加</div>
  <button v-for="r in rows" :key="r.tag" class="tag-item" :class="{active:r.tag===active,editing:r.tag===editing}"
    :data-tag="r.tag" :style="{paddingLeft: (10+r.depth*14)+'px'}" :title="r.virtual?'点击筛选该组（含子标签）':'点击按标签筛选'" @click="select(r.tag)">
    <input v-if="editing===r.tag" v-focus class="tag-rename-input" :value="r.tag" spellcheck="false" aria-label="新标签名" @click.stop
      @keydown.enter.stop.prevent="finish($event,r.tag)" @keydown.esc.stop.prevent="finish($event,r.tag,true)" @blur="finish($event,r.tag)">
    <template v-else>
      <span class="tag-dot" :style="{'--th':hue(r.tag)}"></span><span class="tag-name">#{{ r.tag }}</span><span class="tag-count">{{ r.count }}</span>
      <span v-if="!r.virtual" class="tag-edit" role="button" tabindex="0" title="重命名标签" aria-label="重命名标签" @click.stop="editing=r.tag" @keydown.enter.space.stop.prevent="editing=r.tag"><svg class="ic ic-in"><use href="#i-edit"/></svg></span>
    </template>
  </button>
</template>
