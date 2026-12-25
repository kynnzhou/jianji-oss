<template>
  <div class="modal" id="securityBox" role="dialog" aria-modal="true" aria-labelledby="secHeading">
    <h3 id="secHeading"><svg class="ic" aria-hidden="true"><use href="#i-lock"/></svg>修改密码</h3>
    <label class="modal-label" for="secOldPass">当前密码 · <span id="secUserName">—</span></label>
    <input class="modal-input" type="password" id="secOldPass" autocomplete="current-password" aria-errormessage="secError">
    <label class="modal-label" for="secNewPass">新密码（至少 8 位）</label>
    <input class="modal-input" type="password" id="secNewPass" autocomplete="new-password" aria-errormessage="secError">
    <label class="modal-label" for="secNewPass2">确认新密码</label>
    <input class="modal-input" type="password" id="secNewPass2" autocomplete="new-password" aria-errormessage="secError">
    <div id="secError" role="alert"></div>
    <div id="secSuccess" role="status"></div>
    <div class="modal-actions">
      <button class="ghost-btn" id="btnSecClose">取消</button>
      <button class="ghost-btn primary" id="btnSecChangePass">保存新密码</button>
    </div>
  </div>
</template>
