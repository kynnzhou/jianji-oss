<script setup lang="ts">
import SettingsTabs from './SettingsTabs.vue'
import SettingsSecurity from './SettingsSecurity.vue'
import SettingsAi from './SettingsAi.vue'
import SettingsData from './SettingsData.vue'
import SettingsDev from './SettingsDev.vue'
import SettingsAbout from './SettingsAbout.vue'
defineProps<{active:string}>()
</script>
<template>
    <section class="settings-center" id="userManageBox" role="dialog" aria-modal="true" aria-labelledby="settingsTitle">
      <header class="settings-head">
        <div>
          <h2 id="settingsTitle"><svg class="ic"><use href="#i-mark"/></svg>简记设置</h2>
          <p>管理账号、智能服务、数据和外部连接</p>
        </div>
        <button class="icon-btn" id="btnUserClose" title="关闭设置" aria-label="关闭设置"><svg class="ic"><use href="#i-x"/></svg></button>
      </header>
      <div class="settings-layout">
        <nav class="settings-nav" aria-label="设置分类" role="tablist"><SettingsTabs :active /></nav>
        <main class="settings-content">
          <SettingsSecurity :active="active==='security'" />
          <SettingsAi :active="active==='ai'" />
          <SettingsData :active="active==='data'" />
          <SettingsDev :active="active==='dev'" />
          <SettingsAbout :active="active==='about'" />
        </main>
      </div>
    </section>
</template>
