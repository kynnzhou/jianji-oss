package com.jianji.jianji_mobile

import android.service.quicksettings.TileService

/** Round49：下拉快捷设置「语音速记」磁贴——点击拉起速记浮层并立即开始录音
 *  （flomo iOS 5.6.3「不打开 App 直接语音记录」的安卓对应物）。
 *  深链 jianji://quick?record=1：与「记一笔」同一条消费路径（pendingQuick → consumeQuick），
 *  record 标记经 consumeQuickRecord 单独取走；应用锁锁定时由 Dart 侧延后到解锁后再录。 */
class VoiceTileService : TileService() {
    override fun onClick() {
        super.onClick()
        launchQuickTile(this, MainActivity.QUICK_RECORD_URI)
    }
}
