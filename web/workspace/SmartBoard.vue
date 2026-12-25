<script setup lang="ts">
import { ref } from 'vue'
import JjIcon from '../ui/JjIcon.vue'
import type { SmartGroup } from './smart'
const props = defineProps<{ groups: SmartGroup[]; hotTags: string[] }>()
const emit = defineEmits<{ open: [id: string]; add: []; retag: [id: string, from: string, to: string] }>()
const target = ref<string | null>(null)
let drag: { noteId: string; fromTag: string } | null = null
function start(event: DragEvent, noteId: string, fromTag: string) {
  if (!event.dataTransfer) return
  drag = { noteId, fromTag }
  event.dataTransfer.setData('text/plain',JSON.stringify(drag))
  event.dataTransfer.effectAllowed = 'move'
}
function reset() { target.value = null; drag = null }
function drop(tag: string) {
  const source = drag
  reset()
  if (source && source.fromTag !== tag && props.groups.some(g => g.tag === source.fromTag && g.rows.some(n => n.id === source.noteId))) {
    emit('retag',source.noteId,source.fromTag,tag)
  }
}
</script>

<template>
  <div class="sv-board">
    <div v-for="g in groups" :key="g.tag" class="sv-col" :data-tag="g.tag" :class="{'sv-drop':target === g.tag}"
      @dragover.prevent="target=g.tag" @dragleave="target=null" @drop.prevent="drop(g.tag)">
      <div class="sv-col-h"><span class="sv-dot" /><b>{{ g.tag ? '#'+g.tag : '未分组' }}</b><span class="sv-cnt">{{ g.rows.length }}</span></div>
      <div class="sv-col-body">
        <button v-for="row in g.rows" :key="row.id" class="sv-card" draggable="true" :data-note-id="row.id" :data-from-tag="g.tag"
          @dragstart="start($event,row.id,g.tag)" @dragend="reset" @click="$emit('open',row.id)">
          <div class="t">{{ row.title }}</div><div class="s">{{ row.snippet }}</div>
          <div class="m"><span><JjIcon name="clock" />{{ row.updated }}</span><span v-if="row.pinned" title="置顶"><JjIcon name="pin" /></span></div>
        </button>
      </div>
    </div>
    <button class="sv-addcol" :title="hotTags.length ? '加入 #'+hotTags[0] : '暂无其他标签'" @click="$emit('add')">
      <JjIcon name="plus" /> 加入分组
    </button>
  </div>
</template>
