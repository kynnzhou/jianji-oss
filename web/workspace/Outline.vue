<script setup lang="ts">
defineProps<{opened:boolean; headings:{line:number; level:number; text:string}[]; jump:(line:number)=>void}>()
</script>
<template>
  <div v-if="!opened" class="ctx-empty">打开一篇笔记后这里显示大纲</div>
  <div v-else-if="!headings.length" class="ctx-empty">正文还没有 # 标题<br>在正文里用 ## 书写标题即可生成大纲</div>
  <button v-for="h in headings" :key="h.line" type="button" class="o-item" :class="{l2:h.level===2,l3:h.level===3}" :data-line="h.line" :title="'跳到「'+h.text+'」'" @click="jump(h.line)">{{ h.text }}</button>
</template>
