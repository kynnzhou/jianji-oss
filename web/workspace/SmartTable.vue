<script setup lang="ts">
import JjIcon from '../ui/JjIcon.vue'
import type { SmartGroup } from './smart'
defineProps<{ groups: SmartGroup[]; count: number; grouped: boolean }>()
defineEmits<{ open: [id: string]; fold: [tag: string] }>()
</script>

<template>
  <div class="sv-table-wrap">
    <table class="sv-table">
      <thead><tr><th style="width:36%">标题</th><th>标签</th><th>笔记本</th><th class="sv-updated">更新时间</th></tr></thead>
      <tbody>
        <template v-for="group in groups" :key="group.tag">
          <tr v-if="grouped" class="sv-tgroup" :class="{fold:group.folded}" :title="group.folded ? '展开分组' : '折叠分组'" @click="$emit('fold',group.tag)">
            <th colspan="4"><button :aria-expanded="!group.folded"><JjIcon name="chevron-down" class="sv-chev" />
              <span class="sv-gname">{{ group.tag ? '#'+group.tag : '未分组' }}</span><span class="sv-gcnt">{{ group.rows.length }} 篇</span>
            </button></th>
          </tr>
          <template v-if="!grouped || !group.folded">
            <tr v-for="row in group.rows" :key="row.id">
              <td class="sv-t" @click="$emit('open',row.id)"><button>{{ row.title }}</button></td>
              <td class="sv-tags"><span v-for="tag in row.tags" :key="tag" class="note-tag">#{{ tag }}</span></td>
              <td>{{ row.notebook }}</td><td>{{ row.updated }}</td>
            </tr>
          </template>
        </template>
      </tbody>
      <tfoot><tr><th colspan="4">共 {{ count }} 篇<template v-if="grouped"> · {{ groups.length }} 组</template></th></tr></tfoot>
    </table>
  </div>
</template>
