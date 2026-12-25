<script setup lang="ts">
import { ref } from 'vue'
const titleField = ref<HTMLInputElement>()
function editTitle() {
  titleField.value?.classList.add('editing')
  titleField.value?.focus()
}
defineProps<{title?:string; time?:string; count?:number; summary?:string; preview?:string; empty?:boolean; create:()=>void}>()
</script>
<template>
  <div v-if="empty" class="editor-empty">
    <div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-file"/></svg></div>
    <p>选择或新建一篇笔记开始书写</p>
    <button id="emptyNewNote" class="ghost-btn" @click="create"><svg class="ic ic-ctl"><use href="#i-plus"/></svg>新建笔记</button>
  </div>
  <template v-else>
    <div class="editor-top">
      <button id="previewTitle" type="button" title="点击编辑标题" @click="editTitle">{{ title }}</button>
      <input id="titleInput" ref="titleField" @blur="titleField?.classList.remove('editing')" class="title-input" placeholder="笔记标题" aria-label="笔记标题" :value="title" :title="title">
      <div class="meta-line">
        <span id="metaTime">更新于 {{ time }}</span><span>·</span><span id="metaLen">{{ count }} 字</span><span>·</span>
        <span id="metaLinks"></span><button id="saveBadge" type="button" class="save-badge" hidden></button>
        <span v-if="summary" class="ai-sum-line" :title="summary"><svg class="ic ic-in" style="color:var(--accent)"><use href="#i-sparkles"/></svg> AI 摘要：{{ summary.slice(0,60) }}{{ summary.length>60?'…':'' }}</span>
      </div>
      <div class="tag-editor">
        <div id="tagChips" class="tag-chips"></div>
        <input id="tagInput" type="text" placeholder="添加标签，回车确认" aria-label="添加标签" autocomplete="off">
      </div>
    </div>
    <div class="editor-main">
      <div id="edMount" class="text-area-wrap"></div>
      <div class="preview">
        <div id="pvJump" class="pv-jump" hidden>
          <span class="pv-jump-copy">命中 <b class="pv-jump-count">0</b> 处</span>
          <span class="pv-jump-actions">
            <button class="pv-jump-btn" data-pv-jump="prev" title="上一处（Shift+Enter）">上一处</button>
            <button class="pv-jump-btn" data-pv-jump="next" title="下一处（Enter）">下一处</button>
            <button class="pv-jump-btn icon-only" data-pv-jump="close" title="退出正文高亮（Esc）" aria-label="退出正文高亮"><svg class="ic"><use href="#i-x"/></svg></button>
          </span>
        </div>
        <div class="preview-inner" v-html="preview || ''"/>
      </div>
    </div>
  </template>
</template>
