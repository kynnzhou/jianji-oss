<script setup lang="ts">
import { onMounted, onUpdated, ref } from 'vue'
const props = defineProps<{ selected?: string; items: { id: string; name: string; current: boolean; time: string; len: number; src: string }[] }>()
defineEmits<{ select: [id: string] }>()
const buttons = ref<HTMLButtonElement[]>([])
function reveal() {
  buttons.value.find(b => b.dataset.id === props.selected)?.scrollIntoView({block:'nearest',inline:'nearest'})
}
onMounted(reveal)
onUpdated(reveal)
</script>

<template>
  <div v-if="items.length <= 1" class="trash-empty">还没有历史版本<br>编辑保存后会自动留版本</div>
  <template v-else>
    <button v-for="row in items" :key="row.id" ref="buttons" class="rev-item" type="button" :data-id="row.id"
      :class="{ active: selected === row.id }" :aria-pressed="selected === row.id" @click="$emit('select',row.id)">
      <span class="v">{{ row.name }}<span v-if="row.current" class="cur">正在使用</span></span>
      <div class="t">{{ row.time }} · {{ row.len }} 字</div>
      <div class="src" :class="{unknown: !row.src}">{{ row.src ? '来自 '+row.src : '来源未记录' }}</div>
    </button>
  </template>
</template>
