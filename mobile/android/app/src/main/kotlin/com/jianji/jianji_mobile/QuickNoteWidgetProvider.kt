package com.jianji.jianji_mobile

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.RemoteViews

/** Round29 A1：桌面 1×1 速记 widget——点击发 jianji://quick 深链进速记浮层（Keep 原则：不进主界面）。 */
class QuickNoteWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val intent = Intent(context, MainActivity::class.java).apply {
            action = Intent.ACTION_VIEW
            data = Uri.parse(MainActivity.QUICK_URI)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        val pending = PendingIntent.getActivity(
            context, 0, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val views = RemoteViews(context.packageName, R.layout.quick_note_widget)
        views.setOnClickPendingIntent(R.id.widget_root, pending)
        manager.updateAppWidget(ComponentName(context, QuickNoteWidgetProvider::class.java), views)
    }
}
