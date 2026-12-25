<script setup lang="ts">
import JjButton from './JjButton.vue'
defineProps<{ busy: boolean; error: string; empty: string }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="dim jj-state" role="status">
    <template v-if="error"><div>{{ error }}</div><JjButton @click="$emit('retry')">重试</JjButton></template>
    <template v-else>{{ busy ? '读取中…' : empty }}</template>
  </div>
</template>
