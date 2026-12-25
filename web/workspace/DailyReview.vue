<script setup lang="ts">
import { onMounted, ref } from 'vue'
import ReviewStats from './ReviewStats.vue'
import JjButton from '../ui/JjButton.vue'
type Row = { id: string; title: string; meta: string }
const props = defineProps<{ totalNotes: number; totalChars: number; streak: number; todayCount: number;
  cells: { day: string; count: number; level: string }[]; today: Row[]; random: Row[] }>()
defineEmits<{ open: [id: string]; refresh: [] }>()
const heatmap = ref<HTMLElement>()
const current = ref(props.cells.length - 1)
const detail = ref('近一年 · 颜色越深当天记录越多（悬停或点按查看日期与篇数）')
function show(i: number) {
  const cell = props.cells[i]
  if (!cell) return
  detail.value = `${cell.day} · ${cell.count} 篇`
  current.value = i
}
function move(event: KeyboardEvent, i: number) {
  const step: Record<string,number> = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 }
  if (!step[event.key]) return
  event.preventDefault()
  const target = heatmap.value?.children[i + step[event.key]] as HTMLElement | undefined
  target?.focus()
}
onMounted(() => { if (heatmap.value) heatmap.value.scrollLeft = heatmap.value.scrollWidth })
</script>

<template>
  <ReviewStats :labels="['笔记总数','总字数','连续记录','今日新建']" :notes="totalNotes" :chars="totalChars" :days="streak" :last="todayCount" />
  <div ref="heatmap" class="heatmap" aria-label="近一年记录热力图">
    <button v-for="(cell,i) in cells" :key="cell.day" type="button" class="hm-cell" :class="cell.level"
      :title="`${cell.day} · ${cell.count} 篇`" :tabindex="current === i ? 0 : -1"
      @focus="show(i)" @mouseenter="show(i)" @click="show(i)" @keydown="move($event,i)" />
  </div>
  <div class="hm-legend" role="status">{{ detail }}</div>
  <div v-for="(rows,i) in [today,random]" :key="i" class="review-block">
    <h4 v-if="!i">今日新建<template v-if="todayCount > today.length && today.length">（最近 {{ today.length }} 篇）</template></h4>
    <h4 v-else>随机回顾 <JjButton id="btnRandomRefresh" class="sm" @click="$emit('refresh')">换一批</JjButton></h4>
    <button v-for="row in rows" :key="row.id" class="review-item" :data-id="row.id" @click="$emit('open',row.id)">
      <span class="t">{{ row.title || '无标题笔记' }}</span><span class="d">{{ row.meta }}</span>
    </button>
    <div v-if="!rows.length" class="backlink-empty">{{ i ? '暂无 7 天前记录的旧笔记' : '今天还没有新笔记' }}</div>
  </div>
</template>
