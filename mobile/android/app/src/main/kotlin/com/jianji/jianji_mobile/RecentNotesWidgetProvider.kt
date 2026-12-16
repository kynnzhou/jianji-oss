package com.jianji.jianji_mobile

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.RemoteViews

/** Round42：最近笔记列表 widget（3×2）——标题栏「+」深链速记，列表由
 *  RecentNotesService 的 Factory 直读镜像库填充；条目点击经 fillInIntent
 *  携 jianji://note/<id> 直达该笔记（模板 openPi + MainActivity 消费）。
 *  数据新鲜度：App 退后台（MainActivity.onStop）与系统周期更新（30 分钟兜底）双路触发。 */
class RecentNotesWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val quick = Intent(context, MainActivity::class.java).apply {
            action = Intent.ACTION_VIEW
            data = Uri.parse(MainActivity.QUICK_URI)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        val quickPi = PendingIntent.getActivity(
            context, 0, quick,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val open = Intent(context, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        val openPi = PendingIntent.getActivity(
            context, 1, open,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        for (id in ids) {
            val views = RemoteViews(context.packageName, R.layout.widget_recent).apply {
                setOnClickPendingIntent(R.id.recent_add, quickPi)
                setOnClickPendingIntent(R.id.recent_header, openPi)
                setRemoteAdapter(R.id.recent_list, Intent(context, RecentNotesService::class.java))
                setEmptyView(R.id.recent_list, R.id.recent_empty)
                setPendingIntentTemplate(R.id.recent_list, openPi)
            }
            manager.updateAppWidget(id, views)
            manager.notifyAppWidgetViewDataChanged(id, R.id.recent_list)
        }
    }
}
