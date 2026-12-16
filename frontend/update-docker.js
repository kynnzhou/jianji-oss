/* 「关于与更新」按服务端的部署形态选升级方式，不用浏览器所在的系统猜。 */
'use strict';

const UPD_COMPOSE_COMMAND = 'docker compose pull && docker compose up -d';

function updDelivery(r) {
  if (r.updateChannel === 'store') return 'store';
  switch (r.serverPlatform) {
    case 'windows': return 'windows_setup';
    case 'fnos': return 'fnos_fpk';
    case 'docker': return 'docker';
    case 'linux': return 'source';
    default: return 'unknown';
  }
}

// 只允许自动下载本平台的包。手动下载的主按钮可以在清单缺项时换色，自动下载不能跟着换包。
function updAutoKey(delivery, files, canManage) {
  if (!canManage || !['windows_setup', 'fnos_fpk'].includes(delivery)) return '';
  return files[delivery]?.urls?.length ? delivery : '';
}

function updDeployHint(delivery, canManage) {
  const info = text => '<div class="modal-info" style="margin-top:10px">' + text + '</div>';
  if (delivery === 'source') {
    return info('这台简记是直接运行源码启动的：更新代码后重启即可。<a href="' + UPD_RELEASES_URL +
      '" target="_blank" rel="noopener noreferrer">打开发布页</a>');
  }
  if (delivery !== 'docker') return info('未能识别安装方式，请联系管理员确认升级方法。');
  if (!canManage) return info('有新版本可用。升级由管理员在服务器上执行升级命令，完成后所有人都会用到新版本。');
  return '<div class="upd-deploy">' +
    '<div class="upd-deploy-head"><b>在服务器上升级</b><span class="upd-deploy-kind">Docker 部署</span></div>' +
    '<div class="upd-deploy-lead">使用官方部署文件时，登录服务器，进入放置 <code>docker-compose.yml</code> 的目录，执行：</div>' +
    '<div class="upd-cmd-row"><pre class="upd-cmd">' + updEsc(UPD_COMPOSE_COMMAND) + '</pre>' +
    '<button type="button" class="ghost-btn" data-upd-copy title="复制这两条升级命令"><svg class="ic"><use href="#i-copy"/></svg>复制升级命令</button></div>' +
    '<div class="modal-info" role="status"></div>' +
    '<div class="modal-info">下载新版本期间简记照常可用，切换时会短暂中断，笔记和设置都保留。</div></div>';
}

function updBindCopy(body) {
  const button = body.querySelector('[data-upd-copy]');
  if (!button) return;
  const feedback = body.querySelector('[role="status"]');
  button.addEventListener('click', async () => {
    feedback.textContent = await copyText(UPD_COMPOSE_COMMAND)
      ? '升级命令已复制' : '复制失败，请选中上方命令手动复制。';
  });
}
