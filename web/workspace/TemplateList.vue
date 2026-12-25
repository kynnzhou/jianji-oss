<script setup lang="ts">
import JjButton from '../ui/JjButton.vue'
type Item = {id: string; name: string; charLen: number}
defineProps<{ items: Item[] }>()
defineEmits<{ action: [action: 'use'|'edit'|'del', item: Item] }>()
</script>

<template>
  <div v-if="!items.length" class="trash-empty">还没有模板<br>在下方填名称与内容即可创建</div>
  <div v-for="item in items" :key="item.id" class="tpl-row">
    <span class="nm" :title="item.name">{{ item.name }} <i>({{ item.charLen }} 字)</i></span>
    <span class="acts">
      <JjButton data-act="use" title="插入到编辑器光标处" @click="$emit('action','use',item)">插入</JjButton>
      <JjButton data-act="edit" title="载入下方表单编辑" @click="$emit('action','edit',item)">编辑</JjButton>
      <JjButton class="danger" data-act="del" title="删除此模板" @click="$emit('action','del',item)">删除</JjButton>
    </span>
  </div>
</template>
