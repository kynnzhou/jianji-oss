/* =========================================================================
 * 简记 · ui.js（阶段1 2026-09-20）
 * 统一弹窗组件：uiConfirm / uiPrompt —— 替换全部原生 confirm()/prompt()。
 * 视觉复用现有 .modal-mask / .modal / .modal-actions / .ghost-btn 体系；
 * 键盘：Enter 确认、Esc 取消（capture 阶段拦截，不与全局 Esc 链抢序）、点遮罩取消。
 * ⚠️ 普通 <script> 共享全局作用域，加载顺序见 index.html（core 之后、render 之前）。
 * ========================================================================= */
'use strict';

function _uiDialog(opts) { return JianjiWorkspace.dialog(opts); }

// 确认弹窗 → Promise<boolean>
function uiConfirm(o) {
  const actions = [
    { text: o.cancelText || '取消', cancel: true },
    { text: o.confirmText || (o.danger ? '删除' : '确认'), danger: !!o.danger, primary: !o.danger },
  ];
  return _uiDialog({ title: o.title, message: o.message, danger: o.danger, actions: actions })
    .then(v => v === true);
}

// 输入弹窗 → Promise<string|null>。
// o = {title, message, label, type, value, placeholder, confirmText, twoPasswords}
// twoPasswords: 重置密码场景 —— 双输入框，两次一致才放行（不再有 prompt 明文回显问题）
function uiPrompt(o) {
  const inputs = [];
  if (o.twoPasswords) {
    inputs.push({ type: 'password', placeholder: o.placeholder || '新密码（至少 8 位）', autocomplete: 'new-password' });
    inputs.push({ type: 'password', placeholder: '再输入一遍确认', autocomplete: 'new-password' });
  } else {
    inputs.push({ type: o.type || 'text', value: o.value, placeholder: o.placeholder, label: o.label });
    const hasSel = Array.isArray(o.selectOptions) && o.selectOptions.length > 0;
    if (hasSel) {
      inputs.push({ options: o.selectOptions, value: o.selectValue, label: o.selectLabel || '' });
    }
    if (o.extraSelect && Array.isArray(o.extraSelect.options) && o.extraSelect.options.length) {
      inputs.push({ options: o.extraSelect.options, value: o.extraSelect.value, label: o.extraSelect.label || '' });
    }
  }
  const validate = o.twoPasswords
    ? (vals) => {
        if (String(vals[0]).length < 8) return '密码至少 8 位';
        if (vals[0] !== vals[1]) return '两次输入不一致';
        return '';
      }
    : (o.validate || null);
  return _uiDialog({
    title: o.title, message: o.message, icon: o.icon,
    inputs: inputs,
    actions: [{ text: o.cancelText || '取消', cancel: true }, { text: o.confirmText || '确定', primary: true }],
    validate: validate,
  }).then(v => {
    if (v === true) return inputs.length > 1 ? inputs.map(() => '') : '';
    if (v === null) return null;
    return ((Array.isArray(o.selectOptions) && o.selectOptions.length) || (o.extraSelect && o.extraSelect.options && o.extraSelect.options.length)) ? v : v[0];
  });
}

/* ==================== 批3-②：弹窗通用可访问性 ====================
 * 全站 .modal-mask/.auth-mask 统一：role=dialog + aria-modal；
 * 打开时焦点进框（优先输入框），关闭时归还触发元素；Tab 在框内循环（capture 层，
 * 叠框取最上层可见者）。刻意只做这三件低风险的事——不拦截 Esc（13 层取消链自有优先级）。
 */
(function initModalA11y() {
  const SEL = '.modal-mask, .auth-mask';
  const FOCUSABLE = 'input:not([type=hidden]):not([disabled]),select:not([disabled]),textarea:not([disabled]),button:not([disabled]),[tabindex]:not([tabindex="-1"])';
  const lastFocus = {};

  function isVisible(el) {
    // 注意：position:fixed 元素 offsetParent 恒为 null，不能用它判可见
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  function visibleTopModal() {
    const arr = [];
    document.querySelectorAll(SEL).forEach(function (m) {
      if (!m.hidden && isVisible(m)) arr.push(m);
    });
    return arr.length ? arr[arr.length - 1] : null;
  }

  function focusInto(m) {
    const first = m.querySelector('input:not([type=hidden]):not([disabled]),select,textarea')
      || m.querySelector(FOCUSABLE);
    if (first) setTimeout(function () { try { first.focus({ preventScroll: true }); } catch (e) { first.focus(); } }, 0);
  }

  document.querySelectorAll(SEL).forEach(function (m) {
    m.setAttribute('role', 'dialog');
    m.setAttribute('aria-modal', 'true');
  });
  if (typeof MutationObserver !== 'undefined') {
    const obs = new MutationObserver(function (list) {
      list.forEach(function (mu) {
        const m = mu.target;
        if (m.hidden) {
          const lf = lastFocus[m.id];
          if (lf && document.contains(lf) && isVisible(lf)) { try { lf.focus(); } catch (e) { /* 触发钮已消失 */ } }
          lastFocus[m.id] = null;
        } else {
          lastFocus[m.id] = document.activeElement;
          focusInto(m);
        }
      });
    });
    document.querySelectorAll(SEL).forEach(function (m) {
      obs.observe(m, { attributes: true, attributeFilter: ['hidden'] });
    });
  }
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab') return;
    const m = visibleTopModal();
    if (!m) return;
    const fs = Array.prototype.filter.call(m.querySelectorAll(FOCUSABLE), function (el) {
      return isVisible(el) || el === document.activeElement;
    });
    if (!fs.length) return;
    const first = fs[0], last = fs[fs.length - 1];
    const cur = document.activeElement;
    if (!m.contains(cur)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); return; }
    if (e.shiftKey && cur === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && cur === last) { e.preventDefault(); first.focus(); }
  }, true);
})();

// 所有异步提交统一使用同一可见域的 busy 状态，防止连点重复写入。
function setButtonBusy(button, busy) {
  button.disabled = busy;
  if (busy) button.setAttribute('aria-busy', 'true');
  else button.removeAttribute('aria-busy');
}

// 登录与注册共用请求锁，回车和鼠标提交的反馈一致。
function setAuthBusy(busy) {
  authBusy = busy;
  for (const sel of ['#btnAuthLogin', '#btnAuthRegister']) setButtonBusy($(sel), busy);
}

async function withButtonBusy(button, action) {
  if (!button || button.getAttribute('aria-busy') === 'true') return;
  setButtonBusy(button, true);
  try {
    return await action();
  } finally {
    setButtonBusy(button, false);
  }
}

function bindBusyClick(selector, handler) {
  const button = $(selector);
  if (button) button.addEventListener('click', (event) => withButtonBusy(button, () => handler(event)));
}

// 把一份内容存成本地文件——全站下载的唯一出口（导出笔记 / 全量导出 / 技能包）。
// 临时 <a download> 要先挂进文档再点（游离节点在部分浏览器里不触发下载）；地址稍后再释放，
// 立刻 revoke 会让还没开始的下载拿不到内容。
function downloadBlob(blob, filename) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
