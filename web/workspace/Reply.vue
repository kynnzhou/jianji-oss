<script setup lang="ts">
defineProps<{html:string; raw?:string; streaming?:boolean}>()
</script>
<template>
  <div class="msg-bubble" :data-raw="raw">
    <div v-html="html"/>
    <span v-if="streaming" class="msg-cursor"></span>
    <div v-else-if="raw" class="msg-acts">
      <button type="button" data-msg-act="copy" title="复制回复"><svg class="ic ic-in" aria-hidden="true"><use href="#i-copy"/></svg> 复制</button>
      <button type="button" data-msg-act="insert" title="插入到当前编辑的笔记光标处"><svg class="ic ic-in" aria-hidden="true"><use href="#i-edit"/></svg> 插入到笔记</button>
      <button type="button" data-msg-act="replace" title="用本条回复替换当前笔记的整篇正文（原文本自动进历史版本，可回滚）"><svg class="ic ic-in" aria-hidden="true"><use href="#i-sync"/></svg> 整篇替换</button>
    </div>
  </div>
</template>
