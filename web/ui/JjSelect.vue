<script setup lang="ts">
import JjIcon from './JjIcon.vue'
defineOptions({ inheritAttrs: false })
const value = defineModel<string>({ required: true })
defineProps<{ id: string; label: string }>()
</script>

<template>
  <span class="sel-wrap">
    <select :id="id" v-bind="$attrs" v-model="value" class="ac-inp" :aria-label="label"><slot /></select>
    <JjIcon class="sel-chev" name="chevron-down" />
  </span>
</template>
