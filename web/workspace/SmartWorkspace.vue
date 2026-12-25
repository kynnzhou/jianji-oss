<script setup lang="ts">
import JjButton from '../ui/JjButton.vue'
import JjIcon from '../ui/JjIcon.vue'
import SmartBoard from './SmartBoard.vue'
import SmartTable from './SmartTable.vue'
import type { SmartGroup } from './smart'
defineProps<{ name: string; meta: string; table: boolean; grouped: boolean; groups: SmartGroup[]; count: number; hotTags: string[] }>()
defineEmits<{ open: [id: string]; toggle: []; fold: [tag: string]; add: []; retag: [id: string, from: string, to: string] }>()
</script>

<template>
  <div class="sv-head">
    <JjButton id="svBack" class="sm" icon="chevron-left">返回</JjButton>
    <b>{{ name }}</b><span class="sv-meta">{{ meta }}</span><span class="sv-spacer" />
    <div class="sv-mode-sw">
      <button data-sv-mode="board" title="看板（按标签分组）" :aria-pressed="!table" :class="{on:!table}">看板</button>
      <button data-sv-mode="table" title="表格" :aria-pressed="table" :class="{on:table}">表格</button>
    </div>
    <JjButton v-if="table" id="svGroupSw" class="sm sv-groupsw" :class="{on:grouped}" :aria-pressed="grouped"
      title="表格按标签分组（组头点击可折叠）" @click="$emit('toggle')">按标签分组</JjButton>
    <JjButton id="svEdit" class="sm">编辑条件</JjButton>
    <button class="icon-btn" id="svDelete" title="删除此智能视图" aria-label="删除此智能视图"><JjIcon name="trash" /></button>
  </div>
  <div class="sv-body">
    <div v-if="!count" class="trash-empty">暂无符合条件的笔记，可修改筛选条件</div>
    <SmartTable v-if="table" :groups="groups" :count="count" :grouped="grouped" @open="$emit('open',$event)" @fold="$emit('fold',$event)" />
    <SmartBoard v-else :groups="groups" :hot-tags="hotTags" @open="$emit('open',$event)" @add="$emit('add')"
      @retag="(id,from,to) => $emit('retag',id,from,to)" />
  </div>
</template>
