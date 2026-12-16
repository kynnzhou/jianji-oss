package com.jianji.jianji_mobile

import android.app.PendingIntent
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.service.quicksettings.TileService

/** Round44：下拉快捷设置「记一笔」磁贴——点击即拉起速记捕获页。
 *  复用 jianji://quick 深链，与速记 widget/分享面板同一条 Dart 消费路径
 *  （MainActivity.pendingQuick → consumeQuick），不新增通道。 */
class QuickTileService : TileService() {
    override fun onClick() {
        super.onClick()
        launchQuickTile(this, MainActivity.QUICK_URI)
    }
}

/** 磁贴 → 速记浮层：拉起 MainActivity 并带速记深链。Round49 起两块磁贴共用
 *  （[uri] 为 QUICK_RECORD_URI 时点开即录）。磁贴点击会把页面带到前台，
 *  录音在前台开始——系统不允许后台起录。 */
internal fun launchQuickTile(service: TileService, uri: String) {
    val intent = Intent(service, MainActivity::class.java).apply {
        action = Intent.ACTION_VIEW
        data = Uri.parse(uri)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
    // 两块磁贴各用一个请求码，PendingIntent 互不覆盖
    val requestCode = if (uri == MainActivity.QUICK_RECORD_URI) 3 else 2
    // API 34+ 只收 PendingIntent 重载；旧系统沿用 Intent 直拉（已弃用但可用）
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
        val pi = PendingIntent.getActivity(
            service, requestCode, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        service.startActivityAndCollapse(pi)
    } else {
        @Suppress("DEPRECATION")
        service.startActivityAndCollapse(intent)
    }
}
