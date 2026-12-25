<script setup lang="ts">
defineProps<{active:boolean}>()
</script>
<template>
<div class="ac-pane settings-pane" id="acAbout" :hidden="!active" role="tabpanel" aria-labelledby="tab-about">
            <div class="settings-page-title"><h3>关于与更新</h3><p>检查新版本；升级自动校验来源与完整性，数据始终保留。</p></div>
        <section class="settings-card">
          <div class="settings-card-head"><div><h4>当前版本</h4><p>每天自动检查一次新版本</p></div>
            <span class="upd-badge" id="updBadge" hidden></span></div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <span style="font-size:20px;font-weight:700" id="updCurVer">—</span>
            <button class="ghost-btn primary" style="margin-left:auto" id="btnUpdCheck"><svg class="ic"><use href="#i-sync"/></svg>检查更新</button>
          </div>
          <div id="updBody"></div>
          <div class="modal-info" id="updLastCheck">上次检查：—</div>
          <div class="modal-info" id="updVerifyHint" hidden>更新来源与校验机制：docs/updates-json.md（ed25519 清单签名 + SHA-256 双重校验，镜像仅作通道）；各端「最后一步」见上方下载列表行内说明。</div>
        </section>
        <!-- Round67：「手机上用」卡片（设计稿 design/round67-mobile-entry.html）——服务器地址二维码 + 安卓安装包地址。
             二维码里是普通网页地址（/mobile.html），相机、微信、浏览器扫都能开；落地页再引导打开 App 并自动填好地址。
             窄屏不显示二维码，安卓直接给「打开简记 App」按钮。渲染在 mobile-entry.js，所有登录用户可见 -->
        <section class="settings-card" id="mobileEntryCard">
          <div class="settings-card-head"><div><h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px;color:var(--accent)"><use href="#i-phone"/></svg> 手机上用</h4><p>手机扫码就能连上这台服务器，不用手输地址。</p></div></div>
          <div class="mobile-entry">
            <div class="mobile-entry-qr" id="mobileEntryQr" role="img" aria-label="服务器地址二维码"></div>
            <ol class="mobile-entry-steps">
              <li><span class="n">1</span><span class="tx">安卓手机上装好「简记」App<br><a class="ghost-btn sm mobile-entry-dl" id="mobileEntryDl" target="_blank" rel="noopener noreferrer" title="在新窗口打开下载页，选名字带 android 的安装包"><svg class="ic"><use href="#i-external"/></svg>下载安装包</a></span></li>
              <li class="qr-only"><span class="n">2</span><span class="tx">用手机相机或微信扫左边的码</span></li>
              <li class="qr-only"><span class="n">3</span><span class="tx">点「打开简记」，服务器地址会自动填好</span></li>
              <li class="on-phone"><span class="n">2</span><span class="tx">点「打开简记 App」，服务器地址会自动填好<br><button type="button" class="ghost-btn sm" id="btnMobileEntryOpen"><svg class="ic"><use href="#i-external"/></svg>打开简记 App</button></span></li>
            </ol>
          </div>
          <div class="mobile-entry-addr">
            <span>服务器地址</span>
            <code id="mobileEntryAddr"></code>
            <button type="button" class="ghost-btn sm" id="btnMobileEntryCopy" title="复制这个地址，发到手机上也能用"><svg class="ic"><use href="#i-copy"/></svg><span>复制</span></button>
            <span class="copied" id="mobileEntryCopied" hidden><svg class="ic" style="width:14px;height:14px;vertical-align:-2px"><use href="#i-check"/></svg> 已复制</span>
            <span class="sel-wrap" id="mobileEntryPick" hidden><select class="modal-input sel" id="mobileEntrySel" style="height:32px;font-size:var(--fs-2);min-width:230px" title="手机扫了连不上时，在这里换一个地址"></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span>
          </div>
          <div class="modal-info mobile-entry-hint" id="mobileEntryHint"></div>
        </section>
          </div>
</template>
