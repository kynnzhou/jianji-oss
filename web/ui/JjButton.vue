<script setup lang="ts">
import JjIcon from './JjIcon.vue'
defineProps<{ title?: string; icon?: string; primary?: boolean; id?: string; disabled?: boolean; hidden?: boolean }>()
defineEmits<{ click: [event: MouseEvent] }>()
</script>

<template>
  <button :id="id" :title="title" :disabled="disabled" :hidden="hidden" @click="$emit('click', $event)" type="button" class="ghost-btn" :class="{ primary }">
    <JjIcon v-if="icon" :name="icon" /> <slot />
  </button>
</template>
