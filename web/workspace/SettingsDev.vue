<script setup lang="ts">
defineProps<{active:boolean}>()
</script>
<template>
<div class="ac-pane settings-pane" id="acDev" :hidden="!active" role="tabpanel" aria-labelledby="tab-dev">
            <div class="settings-page-title"><h3>开发者工具</h3><p>管理开放 API、MCP 和 Webhook 连接。</p></div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-key"/></svg> 开放 API 令牌</h4>
          <div id="tokenList"></div>
          <div style="display:flex;gap:8px;margin-top:4px;flex-wrap:wrap">
            <button class="ghost-btn" id="btnTokenAdd"><svg class="ic"><use href="#i-plus"/></svg>新建令牌</button>
            <button class="ghost-btn" id="btnTokenAddRo" title="只能查询和读取，不能修改笔记——适合只想让 AI 看笔记的场景"><svg class="ic"><use href="#i-plus"/></svg>新建只读令牌</button>
            <button class="ghost-btn" id="btnBmGen" title="生成书签栏剪藏代码：在任意网页点一下，把标题、选中文字和链接带进简记的快速捕获框（不含令牌）"><svg class="ic"><use href="#i-share"/></svg>生成剪藏书签</button>
          </div>
          <div id="newTokenBox" class="newtoken" hidden></div>
          <div class="modal-info" style="margin-top:8px">令牌即身份（<code>X-Access-Token</code> 请求头，MCP 远程接入用 <code>Authorization: Bearer</code>），开放 API 与 MCP 两个出口共用；库里只存哈希，明文仅创建时展示一次。
            「只读」令牌只能查询和读取，所有会修改笔记的请求都会被拒绝。</div>
          <div class="mcp-log-wrap" id="mcpWriteLogWrap">
            <div class="mcp-log-head">
              <span>外部 / MCP 最近改动与一键还原</span>
              <button class="ghost-btn sm" type="button" id="btnMcpLogRefresh">刷新</button>
            </div>
            <div class="mcp-log-list" id="mcpWriteLogList"><div class="backlink-empty">加载中…</div></div>
          </div>
        </div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-bot"/></svg> MCP 工具<span class="mcp-count" id="mcpToolCount">18 个</span></h4>
          <div class="modal-info">让 Claude、Cursor、Cherry Studio 等 AI 客户端直接检索、读写你的笔记（搜索、按笔记本浏览、只改一段、追加、回到上一版、按大纲分节精读）。
            <b>远程接入</b>只需一个地址加一个令牌，手机和网页版客户端都能连。</div>

          <div class="mcp-addr">
            <span>服务器地址</span>
            <span class="mcp-url" id="mcpUrl" title="点击复制服务器地址" role="button" tabindex="0"><code>/mcp</code><svg class="ic" aria-hidden="true"><use href="#i-link"/></svg></span>
            <button class="ghost-btn sm" id="btnUrlCopy" title="复制服务器地址"><svg class="ic"><use href="#i-copy"/></svg>复制</button>
          </div>

          <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap;align-items:center">
            <span class="sel-wrap" style="flex:1 1 220px;min-width:0"><select class="modal-input sel sel-sm" id="mcpTokenSel" title="选择用于 MCP 的令牌"></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span>
            <button class="ghost-btn" id="btnMcpToken" style="white-space:nowrap;flex:none"><svg class="ic"><use href="#i-plus"/></svg>生成 MCP 令牌</button>
            <button class="ghost-btn" id="btnMcpTokenRo" style="white-space:nowrap;flex:none" title="新建一个只能查询和读取的令牌：AI 不会修改笔记"><svg class="ic"><use href="#i-plus"/></svg>生成只读 MCP 令牌</button>
          </div>

          <div class="modal-info mcp-ro" id="mcpRoTip" hidden><svg class="ic" aria-hidden="true"><use href="#i-shield"/></svg><span id="mcpRoText"></span></div>

          <div class="mcp-tabs" id="mcpTabs" role="tablist">
            <button class="mcp-tab on" data-c="json">通用配置</button>
            <button class="mcp-tab" data-c="claude">Claude Code</button>
          </div>
          <pre class="mcp-json" id="mcpConfigBox" hidden></pre>
          <div class="mcp-actions" id="mcpActions" hidden>
            <button class="ghost-btn" id="btnMcpCopy"><svg class="ic"><use href="#i-share"/></svg>复制客户端配置</button>
            <span class="mcp-hint" id="mcpHint"></span>
          </div>

          <div class="modal-info mcp-warn settings-note-warn" id="mcpWarn" hidden></div>

          <div class="modal-info" style="margin-top:8px;display:flex;gap:7px;align-items:flex-start"><svg class="ic" style="width:14px;height:14px;flex:none;margin-top:2px"><use href="#i-shield"/></svg>
            <span>令牌等同你的账号密码，只交给可信的客户端；离开局域网使用前请先为简记开启 HTTPS。<br><span id="mcpFlow"></span></span></div>

          <div class="mcp-skill">
            <div class="mcp-skill-head"><svg class="ic" aria-hidden="true"><use href="#i-file"/></svg>
              <span><span class="mcp-skill-title">使用说明技能包</span> <span class="mcp-hint" id="mcpSkillDesc"></span></span></div>
            <div class="mcp-actions">
              <button class="ghost-btn" id="btnSkillCopy" title="把技能说明全文复制到剪贴板，可直接粘贴给 AI 客户端"><svg class="ic"><use href="#i-copy"/></svg>复制技能说明</button>
              <button class="ghost-btn" id="btnSkillZip" title="下载 jianji.zip（里面是 jianji/SKILL.md）"><svg class="ic"><use href="#i-share"/></svg>下载技能包</button>
            </div>
            <div class="mcp-hint" id="mcpSkillHint" style="margin-top:6px"></div>
          </div>
          <div class="mcp-admin-tools" id="mcpAdminTools" hidden></div>

          <details class="mcp-local" id="mcpLocal" hidden>
            <summary>本地接入（在运行简记的那台电脑上，以本地程序方式连接）</summary>
            <div class="modal-info" style="font-size:11px">仅当 AI 客户端和简记服务端在同一台电脑时可用：由客户端启动一个本地小程序，凭下方令牌读写笔记。工具与远程接入完全相同。</div>
            <pre class="mcp-json" id="mcpLocalBox" style="margin-top:8px"></pre>
            <button class="ghost-btn" id="btnMcpLocalCopy" style="margin-top:6px"><svg class="ic"><use href="#i-share"/></svg>复制本地接入配置</button>
          </details>
        </div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-cloud"/></svg> Webhook 通知</h4>
          <input class="modal-input" id="webhookUrl" placeholder="https://… 接收 POST 通知的地址（清空保存即清除）">
          <div style="display:flex; gap:8px; margin-top:8px; align-items:center">
            <button class="ghost-btn primary" id="btnWebhookSave" style="padding:4px 14px;flex:none"><svg class="ic"><use href="#i-check"/></svg>保存</button>
            <button class="ghost-btn" id="btnWebhookTest" style="padding:4px 14px;flex:none"><svg class="ic"><use href="#i-send"/></svg>发送测试</button>
            <span style="font-size:11px;color:var(--text-2)">事件：note.created / updated / deleted</span>
          </div>
          <div class="auth-error" id="webhookError"></div>
          <div class="webhook-secret" id="webhookSecretBox" hidden>
            <strong>签名密钥只显示这一次</strong>
            <p>请现在复制并保存到接收端。关闭后无法再次读取；遗失时需要清除并重新配置 Webhook。</p>
            <div class="webhook-secret-row"><code id="webhookSecretValue"></code><button class="ghost-btn" id="btnWebhookSecretCopy"><svg class="ic"><use href="#i-copy"/></svg>复制密钥</button></div>
          </div>
          <div class="modal-info" id="webhookSecretStatus" hidden></div>
        </div>
          </div>
</template>
