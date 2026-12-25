<script setup lang="ts">
defineProps<{active:boolean}>()
</script>
<template>
<div class="ac-pane settings-pane" id="acSecurity" :hidden="!active" role="tabpanel" aria-labelledby="tab-security">
            <div class="settings-page-title"><h3>账号与安全</h3><p>管理登录信息、密码和已登录设备。</p></div>

        <div class="um-section" id="adminConsoleCard" hidden>
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-users"/></svg> 管理控制台</h4>
          <div class="modal-info">管理用户、邀请链接和审计日志</div>
          <button class="ghost-btn primary" id="btnOpenAdmin" style="margin-top:6px"><svg class="ic"><use href="#i-send"/></svg>打开控制台</button>
        </div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-lock"/></svg> 登录与安全</h4>
          <div class="modal-info" id="selfLoginName">登录名：读取中…</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button class="ghost-btn" id="btnSecurity"><svg class="ic"><use href="#i-key"/></svg>修改密码</button>
            <button class="ghost-btn" id="btnSelfRename" hidden><svg class="ic"><use href="#i-edit"/></svg>修改登录名</button>
            <button class="ghost-btn" id="btnSelfDisplay"><svg class="ic"><use href="#i-edit"/></svg>改显示名</button>
          </div>
        </div>
        <!-- Round67：访问加密——如实显示当前连接的加密状态（已加密 / 局域网内访问 / 未加密的公网连接），
             点按钮看加密做法（弹窗分管理员 / 普通成员两版）。渲染在 access-hint.js -->
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-shield"/></svg> 访问加密</h4>
          <div class="conn-indicator static" id="secAccessState" data-state="">
            <span class="dot"></span>
            <span class="conn-copy"><strong id="secStateTitle">读取中…</strong><small id="secStateSub">正在判断当前连接</small></span>
          </div>
          <button class="ghost-btn" id="btnAccessGuide" style="margin-top:8px"><svg class="ic"><use href="#i-shield"/></svg><span id="btnAccessGuideTx">查看加密方法</span></button>
        </div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-cloud"/></svg> 活跃会话
            <button class="ghost-btn sm" id="btnRevokeOthers" style="float:right" hidden>全部下线（保留此设备）</button></h4>
          <div class="modal-info" id="mySessionList" role="status"></div>
        </div>
          </div>
</template>
