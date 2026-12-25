<script setup lang="ts">
import type { List } from './types'
import NoteContent from './NoteContent.vue'
import Month from './Month.vue'
defineProps<List>()
</script>
<template>
  <Month v-if="calendar" :calendar />
  <div v-if="empty" class="empty-note">
    <div v-if="!calendar" class="big"><svg class="ic" style="width:30px;height:30px"><use :href="timeline?'#i-clock':'#i-file'"/></svg></div>
    <p>{{ empty }}</p>
  </div>
  <template v-for="(row,index) in rows" :key="row.id">
    <div v-if="row.heading" class="tl-day">{{ row.heading }} <span class="cnt">{{ row.count }} 篇</span></div>
    <div class="note-row" role="listitem">
      <button :class="[row.timeline?'tl-item':'note-item',{active:row.id===current,'with-cb':selecting}]"
        :data-id="row.id" :aria-pressed="selecting ? selected.has(row.id) : undefined" :style="{'--i':index}"
        :draggable="!selecting && !calendar && !row.timeline && !row.hit">
        <NoteContent :row />
      </button>
      <button v-if="!selecting" type="button" class="note-more icon-btn" :data-id="row.id" title="更多操作" :aria-label="'更多操作：'+(row.label || row.title || '无标题笔记')" aria-expanded="false"><svg class="ic" aria-hidden="true"><use href="#i-more"/></svg></button>
    </div>
  </template>
</template>
