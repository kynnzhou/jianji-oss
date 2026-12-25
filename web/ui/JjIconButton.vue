<script setup lang="ts">
import JjIcon from './JjIcon.vue'
defineProps<{ icon: string; title: string; danger?: boolean }>()
defineEmits<{ click: [event: MouseEvent] }>()
</script>

<template>
  <button @click="$emit('click', $event)" type="button" class="ri" :class="{ dgr: danger }" :title="title" :aria-label="title">
    <JjIcon :name="icon" />
  </button>
</template>
