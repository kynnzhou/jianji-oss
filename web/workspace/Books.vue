<script setup lang="ts">
import PrivacyMark from './PrivacyMark.vue'
interface Book { id: string; name: string; count: number; hidden: boolean; mark?: {title:string; text:string} }
defineProps<{
  books: Book[]; current: string | null; open: (id: string) => void; rename: (b: Book) => void
  remove: (id: string) => void; toggle?: (id: string, name: string) => void
}>()
const label = (book: Book) => book.hidden ? '恢复到全部笔记' : '从全部笔记隐藏'
</script>
<template>
  <div v-for="b in books" :key="b.id" class="book">
    <button class="notebook-item" :data-id="b.id" :class="{active:b.id===current}" :title="b.name" @click="open(b.id)">
      <span class="nb-icon"><svg class="ic" aria-hidden="true"><use href="#i-folder"/></svg></span>
      <span class="nb-name">{{ b.name }}</span>
      <PrivacyMark v-if="b.mark" :mark="b.mark" book/>
      <span class="nb-count">{{ b.count }}</span>
      <span class="nb-edit" title="重命名笔记本" role="button" tabindex="0" aria-label="重命名笔记本" @click.stop="rename(b)" @keydown.enter.space.stop.prevent="rename(b)"><svg class="ic ic-ctl"><use href="#i-edit"/></svg></span>
      <span class="nb-del" title="删除笔记本" role="button" tabindex="0" aria-label="删除笔记本" @click.stop="remove(b.id)" @keydown.enter.space.stop.prevent="remove(b.id)"><svg class="ic ic-ctl"><use href="#i-x"/></svg></span>
    </button>
    <button v-if="toggle" type="button" class="ghost-btn nb-hide" :data-hide="b.id" :title="label(b)" :aria-label="b.name+'，'+label(b)" :aria-pressed="b.hidden" @click.stop="toggle(b.id,b.name)">{{ b.hidden?'恢复':'隐藏' }}</button>
  </div>
</template>
