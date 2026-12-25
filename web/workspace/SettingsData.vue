<script setup lang="ts">
defineProps<{active:boolean}>()
</script>
<template>
<div class="ac-pane settings-pane" id="acData" :hidden="!active" role="tabpanel" aria-labelledby="tab-data">
            <div class="settings-page-title"><h3>数据与存储</h3><p>导入、导出并查看附件占用情况。</p></div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-cloud"/></svg> 数据导出 / 导入</h4>
          <label class="switch"><input type="checkbox" id="expAttachments" checked><span class="slider"></span><span class="switch-text">包含附件文件</span></label>
          <label class="switch"><input type="checkbox" id="expTrash"><span class="slider"></span><span class="switch-text">包含回收站笔记（导出到「回收站/」目录）</span></label>
          <div style="display:flex;gap:8px;margin-top:6px;flex-wrap:wrap">
            <button class="ghost-btn" id="btnExportAll" title="全部笔记打包为 zip 下载"><svg class="ic"><use href="#i-cloud"/></svg>导出全部数据</button>
            <button class="ghost-btn" id="btnImportZip" title="打开导入与迁移中心"><svg class="ic"><use href="#i-file"/></svg>导入与迁移</button>
          </div>
          <div class="modal-info" style="margin-top:6px">支持简记备份、Markdown/TXT、DOCX、HTML、PDF、Notion、Obsidian 与 Evernote；先扫描预检，确认后才写入。</div>
        </div>
        <div class="um-section">
          <h4><svg class="ic" style="width:15px;height:15px;vertical-align:-2.5px"><use href="#i-cloud"/></svg> 存储与附件</h4>
          <div class="modal-info" id="attachUsage">读取中…</div>
          <button class="ghost-btn" id="btnAttachPurge" style="margin-top:6px;color:var(--danger);border-color:rgba(255,59,48,.35)" hidden>清理未引用附件</button>
        </div>
        <div class="um-section ib-section" id="instanceBackupCard" hidden></div>
          </div>
</template>
