<script setup lang="ts">
defineProps<{tags: string[]; hue: (t:string)=>number}>()
function activate(e: KeyboardEvent) { (e.currentTarget as HTMLElement).click() }
</script>
<template>
  <span v-for="t in tags" :key="t" class="chip" :data-tag="t" :style="{'--th':hue(t)}" title="点击按此标签筛选">
    <span class="chip-name" tabindex="0" role="button" @keydown.enter.space.stop.prevent="activate">#{{ t }}</span>
    <span class="chip-x" tabindex="0" role="button" @keydown.enter.space.stop.prevent="activate" title="移除标签" :aria-label="'移除标签 '+t"><svg class="ic ic-in"><use href="#i-x"/></svg></span>
  </span>
</template>
