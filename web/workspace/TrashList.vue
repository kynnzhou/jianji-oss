<script setup lang="ts">
import { ref } from 'vue'
import JjButton from '../ui/JjButton.vue'
defineProps<{ items: {id: string; title: string; deleted: string; left: number}[] }>()
defineEmits<{ batch: [restore: boolean, ids: string[]] }>()
const selected = ref<string[]>([])
</script>

<template>
  <div v-if="!items.length" class="trash-empty">回收站是空的</div>
  <div v-else class="selbar">
    <span class="cnt">{{ selected.length ? `已选 ${selected.length} 篇` : '批量操作' }}</span>
    <button class="act" data-act="restore-sel" :disabled="!selected.length" @click="$emit('batch',true,[...selected])">恢复所选</button>
    <button class="act danger" data-act="purge-sel" :disabled="!selected.length" @click="$emit('batch',false,[...selected])">彻底删除所选</button>
    <span class="sp" />
    <button class="act" data-act="sel-all" @click="selected = selected.length === items.length ? [] : items.map(n=>n.id)">
      {{ selected.length === items.length ? '取消全选' : '全选' }}
    </button>
  </div>
  <div v-for="row in items" :key="row.id" class="trash-item">
    <input v-model="selected" type="checkbox" class="task-cb trash-cb" :data-id="row.id" :value="row.id" :aria-label="'选择 '+row.title">
    <div class="trash-item-main">
      <div class="trash-item-title">{{ row.title }}</div>
      <div class="trash-item-meta">删除于 {{ row.deleted }} · <span :class="{soon: row.left <= 3}">{{ row.left }} 天后自动清除</span></div>
    </div>
    <JjButton data-act="restore" :data-id="row.id">恢复</JjButton>
    <JjButton class="danger" data-act="purge" :data-id="row.id">彻底删除</JjButton>
  </div>
</template>
