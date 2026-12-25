<script setup lang="ts">
import { computed, ref } from 'vue'
import ReviewStats from './ReviewStats.vue'
const props = defineProps<{ year: number; data: {
  notes: number; chars: number; activeDays: number; topMonth: number; months: number[];
  topTags: {tag: string; count: number}[]; topNotebooks: {name: string; count: number}[];
  longest?: {title: string; charLen: number}
} }>()
const peak = computed(() => Math.max(1,...props.data.months))
const maxRank = computed(() => Math.max(1,...props.data.topNotebooks.map(n => n.count)))
const month = ref(0)
</script>

<template>
  <div v-if="!data.notes" class="trash-empty">{{ year }} 年还没有笔记</div>
  <template v-else>
    <ReviewStats :labels="['新建笔记','写下的字','活跃天数','最多产月份']" :notes="data.notes" :chars="data.chars"
      :days="data.activeDays" :last="`${data.topMonth} 月`" />
    <div class="review-block">
      <h4>逐月新建 <small v-if="month" role="status">{{ month }} 月 · {{ data.months[month-1] }} 篇</small></h4>
      <div class="wrap-bars">
        <button v-for="(count,i) in data.months" :key="i" class="wrap-bar" :class="{peak:i+1 === Number(data.topMonth)}"
          :title="`${i+1} 月 · ${count} 篇`" :aria-label="`${i+1} 月 · ${count} 篇`" @focus="month=i+1" @click="month=i+1" @mouseenter="month=i+1">
          <span class="bar" :style="{height: `${count / peak * 80}px`}" /><span class="lbl">{{ i+1 }}</span>
        </button>
      </div>
    </div>
    <div v-if="data.topTags.length" class="review-block"><h4>年度标签</h4><div class="wrap-tags">
      <span v-for="t in data.topTags" :key="t.tag" class="note-tag">#{{ t.tag }} ×{{ t.count }}</span>
    </div></div>
    <div v-if="data.topNotebooks.length" class="review-block"><h4>最常用笔记本</h4>
      <div v-for="(n,i) in data.topNotebooks" :key="i" class="wrap-rank" :data-count="n.count" :style="{'--ratio': n.count / maxRank}">
        {{ n.name }} — {{ n.count }} 篇
      </div>
    </div>
    <div v-if="data.longest" class="review-block"><h4>最长一篇</h4>
      <div class="wrap-rank">{{ data.longest.title || '无标题' }} — {{ data.longest.charLen }} 字</div>
    </div>
  </template>
</template>
