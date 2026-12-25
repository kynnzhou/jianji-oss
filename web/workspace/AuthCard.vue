<script setup lang="ts">
defineProps<{view: 'login' | 'register' | 'pending' | 'forgot'; error: string}>()
</script>
<template>
    <div class="auth-card">
      <div class="auth-logo"><svg class="brand-mark" aria-hidden="true"><use href="#i-mark"/></svg>简记</div>
      <h2 class="login-heading">登录</h2>
      <h2 class="register-heading">创建账号</h2>
      <h2 class="forgot-heading">忘记密码</h2>
      <p class="auth-sub">三栏笔记 · 多用户 · AI 助手</p>
      <!-- Round67：公网地址 + 未加密时的提醒条（不拦登录；「怎么加密？」在卡片内展开）。access-hint.js 控制 -->
      <div class="auth-hint" id="authHint" role="note" hidden>
        <svg class="ic" aria-hidden="true"><use href="#i-alert"/></svg>
        <div class="tx">现在是通过<b>公网地址、未加密</b>访问的，密码和笔记在传输途中可能被他人看到。
          <button type="button" class="link-btn" id="authMoreLink" aria-expanded="false" aria-controls="authMore">怎么加密？</button>
          <div id="authMore" hidden>
            <p>加密需要管理员在服务器上设置，分三种情况：出门在外用 Tailscale 这类组网工具「回家」访问（最省事）；有自己的域名，用 Caddy 这类反向代理配免费证书；在用内网穿透的，换成带 https 的地址。</p>
            <p>设置好之前，请避免在公共 Wi-Fi 下登录。</p>
          </div>
        </div>
      </div>
      <div id="authLoginView" :hidden="view !== 'login'">
        <label for="authName">用户名</label>
        <input class="auth-input" id="authName" placeholder="请输入用户名" autocomplete="username">
        <label for="authPass">密码</label>
        <input class="auth-input" type="password" id="authPass" placeholder="请输入密码" autocomplete="current-password">
        <button class="auth-btn" id="btnAuthLogin">登录</button>
        <button class="auth-link" id="btnShowRegister">没有账号？创建新用户</button>
        <button class="auth-link" id="btnShowForgot">忘记密码？</button>
      </div>
      <div id="authRegisterView" :hidden="view !== 'register'">
        <!-- Round68：这台服务器怎么才能注册，一进来就说清（auth-registration.js 按注册方式填，design/round68-auth-register.html） -->
        <div class="reg-mode" id="regModeNote" hidden>
          <svg class="ic" aria-hidden="true"><use href="#i-clock"/></svg>
          <div class="tx" id="regModeText"></div>
        </div>
        <label for="regName">用户名</label>
        <input class="auth-input" id="regName" placeholder="新用户名" autocomplete="username">
        <label for="regPass">密码</label>
        <input class="auth-input" type="password" id="regPass" placeholder="密码（至少 8 位）" autocomplete="new-password">
        <label for="regPass2">确认密码</label>
        <input class="auth-input" type="password" id="regPass2" placeholder="确认密码" autocomplete="new-password">
        <!-- 图片验证码：需审核 / 自由注册两档才显示；图在左、输入框在右，点图片换一张 -->
        <div class="reg-captcha" id="regCaptcha" hidden>
          <button type="button" class="cap-img" id="capImg" title="看不清？点一下换一张" aria-label="验证码图片，看不清就点一下换一张"><img id="capPic" alt="验证码图片" width="180" height="60" hidden><span id="capFail" hidden>验证码加载失败<br>点此重试</span></button>
          <label for="regCap">验证码</label>
          <input class="auth-input" id="regCap" placeholder="验证码" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="4">
        </div>
        <div class="cap-tip" id="capTip" hidden><span id="capTipHow">看不清？点图片换一张</span><span>不区分大小写</span></div>
        <label for="regNote">申请说明（可选）</label>
        <textarea class="auth-input auth-textarea" id="regNote" rows="2" maxlength="200" placeholder="申请说明（可选）：给管理员看的一句话，比如你的名字" hidden></textarea>
        <button class="auth-btn" id="btnAuthRegister">创建并进入</button>
        <button class="auth-link" id="btnShowLogin">已有账号？返回登录</button>
      </div>
      <!-- Round68：「需管理员审核」那档提交成功后的单独一页 -->
      <div id="authPendingView" :hidden="view !== 'pending'">
        <div class="auth-done">
          <div class="big"><svg class="ic" aria-hidden="true"><use href="#i-check"/></svg></div>
          <h3>申请已提交</h3>
          <p>管理员审核通过后，用刚才设置的账号和密码就能登录。<br>审核期间尝试登录，会看到「正在等待管理员审核」。</p>
        </div>
        <button class="auth-link" id="btnPendingBack">返回登录</button>
      </div>
      <div id="authForgotView" :hidden="view !== 'forgot'">
        <div class="modal-info">忘记密码请联系管理员：管理员可在「管理控制台 → 用户」中帮你重置。
若你本人是管理员，请在服务器上运行 backend/reset_password.py 应急脚本重置。</div>
        <button class="auth-link" id="btnForgotBack">返回登录</button>
      </div>
      <!-- Round68：登录时的审核状态（审核中 / 未通过）。不是「用户名或密码错误」，用说明条而不是红字 -->
      <div class="auth-note" id="authNote" role="status" hidden>
        <svg class="ic" aria-hidden="true"><use id="authNoteUse" href="#i-clock"/></svg>
        <div class="tx" id="authNoteText"></div>
      </div>
      <div class="auth-error" id="authError" role="alert">{{ error }}</div>
    </div>
</template>
