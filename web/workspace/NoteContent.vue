<script setup lang="ts">
import PrivacyMark from './PrivacyMark.vue'
import type { NoteRow } from './types'
defineProps<{row: NoteRow}>()
</script>
<template>
  <template v-if="row.timeline">
    <span class="tl-time">{{ row.time }}</span>
    <div class="tl-card"><div class="t">{{ row.title }}</div><div v-if="row.snippet" class="s">{{ row.snippet }}</div></div>
  </template>
  <template v-else>
    <!-- Only search hits pass escaped hl() markup; regular text is never interpreted as HTML. -->
    <template v-if="row.hit">
      <span class="note-title" v-html="row.title"/>
      <span v-if="row.snippet" class="note-snippet" v-html="row.snippet"/>
    </template>
    <template v-else>
      <span class="note-title"><svg v-if="row.pinned" class="ic pin-mark" viewBox="0 0 24 24" aria-label="已置顶"><use href="#i-pin"/></svg>{{ row.title }}</span>
      <span v-if="row.snippet" class="note-snippet">{{ row.snippet }}</span>
    </template>
    <span v-if="row.tags.length" class="note-tags"><span v-for="tag in row.tags" :key="tag.name" class="note-tag" :style="{'--th':tag.hue}">#{{ tag.name }}</span><span v-if="row.extra" class="note-tag">+{{ row.extra }}</span></span>
    <span class="note-foot"><span class="note-meta">
      <span v-if="row.hit" class="hit-badge">{{ row.hit }}</span>
      <span v-if="row.book" class="note-nb"><svg class="ic ic-in"><use href="#i-folder"/></svg> {{ row.book }}</span>
      <PrivacyMark v-if="row.mark" :mark="row.mark"/>
      <span class="note-time">{{ row.time }}</span>
    </span></span>
  </template>
</template>
