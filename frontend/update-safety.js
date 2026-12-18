/* =========================================================================
 * 简记 · update-safety.js —— 升级前备份与恢复边界说明（Round63，设计稿 round59-update-safety.html）
 * 独立模块，避免撑大 update.js（近 280 行）。按部署形态给出真实可执行的升级前确认与恢复指引，
 * 不声称自动备份状态已确认，不改变现有验签与下载安装流程。
 * update.js 通过 `typeof updRenderSafetyNote === 'function'` 条件调用，兼容旧单测夹具。
 * ========================================================================= */
'use strict';

const UPD_SAFETY_NOTES = {
  windows_setup: {
    title: '升级前确认与恢复说明（Windows）',
    items: [
      '安装期间简记服务会短暂中断约 10–30 秒，数据目录与附件默认保留。',
      '建议升级前先在「设置 → 数据与存储」导出一份完整 ZIP 备份，再执行覆盖安装。',
      '若安装中断或新版本不兼容，可重新运行本安装包覆盖，或安装历史版本后用 ZIP 备份恢复。',
    ],
  },
  docker: {
    title: '升级前确认与恢复说明（Docker / Linux）',
    items: [
      '拉取新镜像并重建容器期间服务会短暂中断，请确保数据目录已持久化挂载到宿主机卷。',
      '容器重建不等于自动备份：升级前建议先执行一次数据库快照或在网页端导出完整 ZIP。',
      '如升级后出现异常，可将镜像标签切回上一个版本号重启容器回退；有结构变更时请用升级前快照恢复。',
    ],
  },
  fnos_fpk: {
    title: '升级前确认与恢复说明（飞牛 FPK）',
    items: [
      '在飞牛应用中心手动上传并覆盖安装期间，简记服务会短暂重启；笔记数据保留。',
      '应用中心不提供一键自动回滚：升级前建议先在网页端导出完整 ZIP，并确认飞牛侧已有可用快照或备份。',
      '如装完后桌面图标仍指向旧端口，刷新浏览器网页桌面（F5）即可恢复。',
    ],
  },
  android_apk: {
    title: '升级前确认与恢复说明（安卓 APK）',
    items: [
      '覆盖安装会保留当前登录状态与未同步草稿，但应用内不提供自动降级回滚。',
      '升级前建议先下拉同步一次全部笔记，并在「设置 → 导出备份」留存一份 ZIP 副本。',
      '若新版本出现异常，可卸载后安装历史版本 APK 并重新登录同步。',
    ],
  },
};

function updSafetyInfoFor(delivery) {
  if (delivery === 'windows_setup' || delivery === 'docker' || delivery === 'fnos_fpk' || delivery === 'android_apk') {
    return UPD_SAFETY_NOTES[delivery];
  }
  return {
    title: '升级前确认与恢复说明',
    items: [
      '升级会短暂重启服务；建议升级前先在「设置 → 数据与存储」导出完整 ZIP 备份。',
      '如升级失败，请重新下载对应平台安装包重试，或使用升级前备份恢复数据。',
    ],
  };
}

function _updSafetyEsc(s) {
  if (typeof updEsc === 'function') return updEsc(s);
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function updSafetyNoteHtml(delivery) {
  const info = updSafetyInfoFor(delivery);
  const lis = info.items.map(t => '<li>' + _updSafetyEsc(t) + '</li>').join('');
  return '<div class="upd-safety" role="note">' +
    '<div class="upd-safety-t">' + _updSafetyEsc(info.title) + '</div>' +
    '<ul class="upd-safety-ul">' + lis + '</ul>' +
    '</div>';
}

function updRenderSafetyNote(body, delivery) {
  if (!body) return;
  const host = body.querySelector('#updSafetySlot');
  if (host) {
    host.innerHTML = updSafetyNoteHtml(delivery);
    return;
  }
  const existing = body.querySelector('.upd-safety');
  if (existing) existing.remove();
  body.insertAdjacentHTML('beforeend', updSafetyNoteHtml(delivery));
}
