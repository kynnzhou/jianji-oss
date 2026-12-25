<script setup lang="ts">
defineProps<{mark: {title:string; text:string}; book?:boolean}>()
</script>
<template>
  <span :class="book?'nb-noai-mark':'no-ai-mark'" :title="mark.title"><svg class="ic"><use href="#i-shield"/></svg>{{ mark.text }}</span>
</template>
