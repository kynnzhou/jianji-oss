<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ labels: string[]; notes: number; chars: number; days: number; last: string | number }>()
const values = computed(() => [props.notes, props.chars >= 10000 ? (props.chars / 10000).toFixed(1) + ' 万' : props.chars,
  `${props.days} 天`, props.last])
</script>

<template>
  <div class="stat-cards">
    <div v-for="(label,i) in labels" :key="label" class="stat-card">
      <div class="n">{{ values[i] }}</div><div class="l">{{ label }}</div>
    </div>
  </div>
</template>
