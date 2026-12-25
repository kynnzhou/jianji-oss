<script setup lang="ts">
interface RequestRow { id: string; name: string; note?: string; createdAt: number; ip?: string }
defineProps<{
  mode: string; note: {text:string; warn:boolean}; busy: boolean; error: string; items: RequestRow[]
  when: (ts: number) => string; choose: (id: string) => void; act: (r: RequestRow, a: string) => void; refresh: () => void
}>()
const modes = [
  {id:'invite', title:'仅邀请链接', desc:'只有拿到管理员邀请链接的人能注册'},
  {id:'approve', title:'注册需管理员审核', desc:'任何人都能提交申请（要过验证码），你通过后对方才能登录'},
  {id:'open', title:'自由注册', desc:'任何人都能直接创建账号；公网实例慎选'},
]
</script>
<template>
<div class="ac-sub"><h3>谁可以注册</h3><span class="ac-hint">切换后立即生效，不用重启</span></div>
        <div class="ac-opts" id="regModes" role="radiogroup" aria-label="谁可以注册">
          <label v-for="m in modes" :key="m.id" class="ac-opt" :class="{on: mode===m.id}" :data-m="m.id" tabindex="0" role="radio" :aria-checked="mode===m.id" @click="choose(m.id)" @keydown.enter.space.prevent="choose(m.id)">
            <span class="rd"></span><span><b>{{ m.title }}<i class="badge act" :hidden="mode!==m.id">当前</i></b><span>{{ m.desc }}</span></span>
          </label>
        </div>
        <p class="ac-mode-note" id="regModeNote" :class="{warn:note.warn}">{{ note.text }}</p>

        <div class="ac-sub"><h3>待审核</h3><span class="badge mem num" id="regQueueBadge">{{ items.length }}</span><span class="ac-hint">7 天没人处理自动过期 · 这期间对方登录会看到「正在等待管理员审核」</span><span class="ac-sp"></span><button class="ghost-btn" id="btnRegRefresh" :disabled="busy" @click="refresh()" title="重新读取注册方式与待审核列表">刷新</button></div>
        <table class="ac-grid reg-req">
          <thead><tr><th>用户名</th><th>申请说明</th><th>申请时间</th><th>来源地址</th><th></th></tr></thead>
          <tbody id="reqRows">
            <tr v-if="error || !mode || !items.length"><td colspan="5" class="dim" style="text-align:center;padding:24px">{{ error || (!mode ? '读取中…' : '暂无待审核的申请') }}</td></tr>
            <tr v-for="r in error ? [] : items" :key="r.id" :data-id="r.id">
              <td><b>{{ r.name }}</b></td><td class="note"><template v-if="r.note">{{ r.note }}</template><span v-else class="dim">（没填）</span></td>
              <td class="num dim">{{ when(r.createdAt) }}</td><td class="num dim">{{ r.ip || '—' }}</td>
              <td><div class="rowacts acts">
                <button class="ghost-btn sm primary" data-a="approve" :disabled="busy" @click="act(r,'approve')" title="通过：按申请时设的密码建号，对方即可登录">通过</button>
                <button class="ghost-btn sm" data-a="reject" :disabled="busy" @click="act(r,'reject')" title="拒绝：申请人登录时会看到「未通过」和你填的原因（可以不填）">拒绝</button>
              </div></td>
            </tr>
          </tbody>
        </table>
</template>
