package com.jianji.jianji_mobile

import android.content.Context
import android.content.Intent
import android.database.Cursor
import android.net.Uri
import android.database.sqlite.SQLiteDatabase
import android.os.IBinder
import android.widget.RemoteViews
import android.widget.RemoteViewsService

/** Round42：最近笔记列表的数据源——widget 进程只读直开 App 的 drift 镜像库
 *  （jianji_mirror.sqlite，deleted=0 按 updated_at 倒序取 8 条）。
 *  只读打开 WAL 库可能读不到未 checkpoint 的最新写入：widget 场景可接受
 *  （App 退后台即触发一次刷新，见 MainActivity.onStop）。任何异常降级空态。 */
class RecentNotesService : RemoteViewsService() {
    override fun onGetViewFactory(intent: Intent): RemoteViewsService.RemoteViewsFactory =
        Factory(this)

    class Factory(private val ctx: Context) : RemoteViewsService.RemoteViewsFactory {
        private data class Row(val id: String, val title: String, val snippet: String)
        private var rows: List<Row> = emptyList()

        override fun onCreate() {}
        override fun onDataSetChanged() {
            rows = try {
                val db = SQLiteDatabase.openDatabase(
                    ctx.getDatabasePath("jianji_mirror.sqlite").absolutePath,
                    null, SQLiteDatabase.OPEN_READONLY
                )
                try {
                    val out = mutableListOf<Row>()
                    // 固定列名查询（不表别名），镜像库结构由 drift 迁移保证
                    db.rawQuery(
                        "SELECT id, title, content FROM notes WHERE deleted = 0 " +
                            "ORDER BY pinned DESC, updated_at DESC LIMIT 8", null
                    ).use { c: Cursor ->
                        while (c.moveToNext()) {
                            val title = c.getString(1)?.takeIf { it.isNotBlank() } ?: "无标题笔记"
                            val body = c.getString(2) ?: ""
                            val snippet = body.lineSequence().map { it.trim() }
                                .firstOrNull { it.isNotEmpty() && !it.startsWith("#") } ?: "（空）"
                            out.add(Row(c.getString(0), title, snippet.take(40)))
                        }
                    }
                    out
                } finally {
                    db.close()
                }
            } catch (e: Exception) {
                emptyList() // 库未就绪/被占用：空态（布局自带「打开简记查看」提示）
            }
        }

        override fun onDestroy() { rows = emptyList() }
        override fun getCount(): Int = rows.size

        override fun getViewAt(position: Int): RemoteViews {
            val views = RemoteViews(ctx.packageName, R.layout.widget_recent_item)
            val row = rows.getOrElse(position) { return views }
            views.setTextViewText(R.id.item_title, row.title)
            views.setTextViewText(R.id.item_snippet, row.snippet)
            // Round42：条目深链 jianji://note/<id>（fillInIntent 填充模板缺省的 data）
            views.setOnClickFillInIntent(
                R.id.item_root,
                Intent().apply { data = Uri.parse("jianji://note/${row.id}") }
            )
            return views
        }

        override fun getLoadingView(): RemoteViews? = null
        override fun getViewTypeCount(): Int = 1
        override fun getItemId(position: Int): Long = position.toLong()
        override fun hasStableIds(): Boolean = false
    }
}
