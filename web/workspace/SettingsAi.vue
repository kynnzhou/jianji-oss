<script setup lang="ts">
defineProps<{active:boolean}>()
</script>
<template>
<div class="ac-pane settings-pane" id="acAi" :hidden="!active" role="tabpanel" aria-labelledby="tab-ai">
            <div class="settings-page-title"><h3>AI 与智能服务</h3><p>配置问答、语音速记、图片识别和语义检索。</p></div>
            <div class="modal-info" id="aiCfgStatus">正在读取 AI 服务状态…</div>
            <section class="settings-card" id="aiSchedules" aria-label="AI 定时任务"></section>
            <section class="settings-card">
              <div class="settings-card-head"><div><h4>个人使用偏好</h4><p>这些设置只影响当前账号。</p></div></div>
              <div class="settings-grid">
                <label class="settings-field"><span>对话模型</span><span class="sel-wrap"><select class="modal-input sel" id="setModel" title="列表来自 AI 服务配置；默认模型 = 服务端配置的默认"></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span></label>
                <label class="settings-field"><span>建议标签处理</span><span class="sel-wrap"><select class="modal-input sel" id="aiTagMode"><option value="suggest">仅建议（不改笔记标签）</option><option value="apply">自动应用到笔记标签</option></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span></label>
                <label class="switch settings-field-wide"><input type="checkbox" id="aiAutoSummary"><span class="slider"></span><span class="switch-text">新建或大幅修改笔记后自动生成摘要</span></label>
                <label class="settings-field settings-field-wide"><span>给 AI 的长期要求</span><textarea class="settings-textarea" id="aiCustomInstructions" rows="3" maxlength="2100" placeholder="例如：回答尽量用列表；称呼我为「周工」；摘要控制在两句话以内"></textarea><span class="settings-hint-row"><span id="aiCustomInstructionsHint">问答、改写和摘要都会参考。只对本账号生效，手机端同样生效；留空 = 不添加。</span><span id="aiCustomInstructionsCount">0 / 2000</span></span></label>
              </div>
              <div class="modal-info" id="aiUsageLine">用量读取中…</div>
            </section>
            <section class="settings-card">
              <div class="settings-card-head"><div><h4>个人 AI 服务</h4><p>用自己的 API Key 与模型，只作用于本账号的问答与动手整理；语音速记、图片 OCR、语义检索仍用共享服务。</p></div></div>
              <div class="settings-grid">
                <label class="settings-field settings-field-wide"><span>服务来源</span><span class="sel-wrap"><select class="modal-input sel" id="aiPersonalMode" title="个人 Key 存服务器、浏览器不落盘；每日上限照常生效"><option value="global">跟随管理员（共享服务）</option><option value="custom">使用个人服务</option></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span></label>
              </div>
              <div class="settings-grid" id="aiPersonalFields" hidden>
                <label class="settings-field settings-field-wide"><span>接口地址</span><input class="modal-input" id="aiPersonalBaseUrl" placeholder="https://open.bigmodel.cn/api/paas/v4 或局域网内的 Ollama 地址（如 http://192.168.1.50:11434）" autocomplete="off" spellcheck="false"></label>
                <label class="settings-field"><span>协议</span><span class="sel-wrap"><select class="modal-input sel" id="aiPersonalProtocol" title="OpenAI 兼容=绝大多数服务商与本地模型；Anthropic=Claude 协议（GLM Coding Plan 订阅 Key、Claude 官方 API）"><option value="openai">OpenAI 兼容（默认）</option><option value="anthropic">Anthropic（Claude 协议）</option></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span></label>
                <label class="settings-field"><span>模型</span><input class="modal-input" id="aiPersonalModel" placeholder="如 glm-5.3-flash / deepseek-chat" autocomplete="off" spellcheck="false"></label>
                <label class="settings-field"><span>API Key</span><input class="modal-input" type="password" id="aiPersonalKey" placeholder="留空表示不修改" autocomplete="new-password"></label>
              </div>
              <div class="modal-info" id="aiPersonalMeta">个人 AI 服务状态读取中…</div>
              <div class="ai-test-row" id="aiPersonalTestRow" hidden>
                <button type="button" class="ghost-btn sm" id="btnAiTestPersonal"><svg class="ic"><use href="#i-flash"/></svg>测试连接 / 拉取模型</button>
                <span class="ai-test-msg" id="aiTestPersonalStatus" aria-live="polite"></span>
              </div>
            </section>
            <div id="aiAdminSection" hidden>
              <section class="settings-card">
                <div class="settings-card-head"><div><h4>对话服务</h4><p>用于对话问答、摘要、标签建议和自动周报。</p></div><span class="settings-admin-badge">管理员</span></div>
                <div class="settings-grid">
                  <label class="settings-field settings-field-wide"><span>接口地址</span><input class="modal-input" id="aiBaseUrl" placeholder="https://api.deepseek.com" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>协议</span><span class="sel-wrap"><select class="modal-input sel" id="aiProtocol" title="OpenAI 兼容=绝大多数服务商与本地模型；Anthropic=Claude 协议（GLM Coding Plan 订阅 Key、Claude 官方 API）"><option value="openai">OpenAI 兼容（默认）</option><option value="anthropic">Anthropic（Claude 协议）</option></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span></label>
                  <label class="settings-field"><span>默认模型</span><input class="modal-input" id="aiModel" placeholder="默认模型（如 glm-5.3-flash / deepseek-chat）" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>深度推理模型</span><input class="modal-input" id="aiReasonerModel" placeholder="deepseek-reasoner" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>API Key</span><input class="modal-input" type="password" id="aiApiKey" placeholder="留空表示不修改" autocomplete="new-password"></label>
                  <label class="settings-field"><span>每用户每日上限</span><input class="modal-input" type="number" id="aiDailyLimit" min="0" max="100000" placeholder="100（全局默认；管理台可按用户覆盖，0 = 不限）" autocomplete="off"></label>
                  <label class="settings-field"><span>最大输出</span><input class="modal-input" type="number" id="aiMaxTokens" min="256" max="8192" placeholder="8192（思考型模型建议调大）" autocomplete="off"></label>
                </div>
                <div class="ai-test-row">
                  <button type="button" class="ghost-btn sm" id="btnAiTestGlobal"><svg class="ic"><use href="#i-flash"/></svg>测试连接 / 拉取模型</button>
                  <span class="ai-test-msg" id="aiTestGlobalStatus" aria-live="polite"></span>
                </div>
              </section>
              <section class="settings-card">
                <div class="settings-card-head"><div><h4>个人 AI 服务限制</h4><p>约束成员在「个人 AI 服务」里可以填写的接口地址，改完点下方「保存 AI 设置」生效。</p></div><span class="settings-admin-badge">管理员</span></div>
                <label class="switch"><input type="checkbox" id="aiPersonalAllowPrivate"><span class="slider"></span><span class="switch-text">允许填服务器本机地址（如 127.0.0.1）</span></label>
                <div class="modal-info" id="aiPersonalAllowMeta">读取中…</div>
              </section>
              <section class="settings-card">
                <div class="settings-card-head"><div><h4>语音速记</h4><p>接入 OpenAI Whisper 兼容的语音转录服务。</p></div><span class="settings-admin-badge">管理员</span></div>
                <div class="settings-grid">
                  <label class="settings-field settings-field-wide"><span>接口地址</span><input class="modal-input" id="aiAudioBaseUrl" placeholder="https://语音服务域名 或 https://语音服务域名/v1" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>模型</span><input class="modal-input" id="aiAudioModel" placeholder="FunAudioLLM/SenseVoiceSmall" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>API Key</span><input class="modal-input" type="password" id="aiAudioKey" placeholder="留空表示不修改" autocomplete="new-password"></label>
                </div>
              </section>
              <section class="settings-card">
                <div class="settings-card-head"><div><h4>图片 OCR</h4><p>上传图片后自动提取文字，使图片内容可以被搜索。</p></div><span class="settings-admin-badge">管理员</span></div>
                <div class="settings-grid">
                  <label class="settings-field settings-field-wide"><span>接口地址</span><input class="modal-input" id="aiVisionBaseUrl" placeholder="https://api.siliconflow.cn/v1" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>模型</span><input class="modal-input" id="aiVisionModel" placeholder="Qwen/Qwen2.5-VL-32B-Instruct" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>API Key</span><input class="modal-input" type="password" id="aiVisionKey" placeholder="留空表示不修改" autocomplete="new-password"></label>
                </div>
              </section>
              <section class="settings-card">
                <div class="settings-card-head"><div><h4>语义检索</h4><p>使用 Embedding 理解相近含义；未配置时继续使用全文检索。</p></div><span class="settings-admin-badge">管理员</span></div>
                <div class="settings-grid">
                  <label class="settings-field settings-field-wide"><span>接口地址</span><input class="modal-input" id="aiEmbBaseUrl" placeholder="https://api.siliconflow.cn/v1" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>模型</span><input class="modal-input" id="aiEmbModel" placeholder="BAAI/bge-m3" autocomplete="off" spellcheck="false"></label>
                  <label class="settings-field"><span>API Key</span><input class="modal-input" type="password" id="aiEmbKey" placeholder="留空表示不修改" autocomplete="new-password"></label>
                </div>
                <div class="settings-inline-status"><div class="modal-info" id="embStatus"></div><button class="ghost-btn" id="btnEmbRebuild" hidden><svg class="ic"><use href="#i-sync"/></svg>重建向量索引</button></div>
              </section>
              <section class="settings-card">
                <div class="settings-card-head"><div><h4>自动周报</h4><p>每周聚合上周笔记，生成一篇“周报”笔记。</p></div><span class="settings-admin-badge">管理员</span></div>
                <label class="switch"><input type="checkbox" id="aiWeeklyEnable"><span class="slider"></span><span class="switch-text">每周自动生成周报</span></label>
                <div class="ai-weekly-row"><span class="sel-wrap"><select class="modal-input sel" id="aiWeeklyDay" title="每周几生成"><option value="0">周一</option><option value="1">周二</option><option value="2">周三</option><option value="3">周四</option><option value="4">周五</option><option value="5">周六</option><option value="6">周日</option></select><svg class="ic sel-chev" aria-hidden="true"><use href="#i-chevron-down"/></svg></span><input class="modal-input" type="number" id="aiWeeklyHour" min="0" max="23" title="几点生成（24 小时制）" placeholder="8"><span class="ai-weekly-at">点生成</span></div>
              </section>
            </div>
            <div class="settings-note">检索与调用均在服务器完成，浏览器不会保存 API Key。</div>
            <div class="settings-actions"><button class="ghost-btn" id="btnCloseSettings"><svg class="ic"><use href="#i-x"/></svg>取消</button><button class="ghost-btn primary" id="btnSaveSettings"><svg class="ic"><use href="#i-check"/></svg>保存 AI 设置</button></div>
          </div>
</template>
