<script setup lang="ts">
import type { Calendar } from './types'
defineProps<{calendar: Calendar}>()
</script>
<template>
  <div class="cal-head">
    <button id="calPrev" class="cal-nav" title="上个月" aria-label="上个月"><svg class="ic ic-in"><use href="#i-chevron-left"/></svg></button>
    <span class="cal-title">{{ calendar.year }} 年 {{ calendar.month }} 月</span>
    <button id="calNext" class="cal-nav" title="下个月" aria-label="下个月"><svg class="ic ic-in"><use href="#i-chevron-right"/></svg></button>
  </div>
  <div class="cal">
    <span v-for="wd in '一二三四五六日'" :key="wd" class="wd">{{ wd }}</span>
    <span v-for="i in calendar.lead" :key="i" class="d dim"></span>
    <button v-for="({key,count},i) in calendar.days" :key="key" class="d" :class="{today:key===calendar.today, sel:key===calendar.selected}"
      :data-day="key" :title="`${key} · ${count} 篇`" :aria-pressed="key===calendar.selected">{{ i+1 }}<span v-if="count" class="dots"><span v-for="n in Math.min(count,3)" :key="n" class="dot"></span></span></button>
  </div>
  <div class="cal-hint">{{ calendar.selected ? calendar.selected+' 的笔记（再点一下取消）' : '点选某天查看当天笔记 · 圆点 = 当天新建' }}</div>
</template>
