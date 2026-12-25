<script setup lang="ts">
import Reply from './Reply.vue'
interface Message {type:string; content?:string; html?:string; sources?:{id:string; title:string; book:string}[]}
defineProps<{messages:Message[]; open:(id:string)=>void}>()
</script>
<template>
  <div v-if="!messages.length" class="chat-empty">
    <div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-bot"/></svg></div>
    <p>基于你的笔记提问<br>自动检索最相关的笔记片段<br>回答逐字流式生成，支持多轮追问</p>
  </div>
  <template v-for="(m,i) in messages" :key="i">
    <div v-if="m.sources" class="chat-sources">
      <div class="chat-sources-title"><svg class="ic" style="width:12px;height:12px;vertical-align:-1.5px"><use href="#i-file"/></svg> 参考笔记（点击打开）</div>
      <button v-for="s in m.sources" :key="s.id" class="source-chip" :title="'打开笔记：'+s.title" @click="open(s.id)">
        <span class="source-title">{{ s.title }}</span><span class="source-nb">{{ s.book }}</span>
      </button>
    </div>
    <div v-else :class="['chat-msg',m.type]">
      <div v-if="m.type==='user'" class="msg-bubble">{{ m.content }}</div>
      <Reply v-else :html="m.html || ''" :raw="m.type==='assistant'?m.content:undefined" />
    </div>
  </template>
</template>
