package com.jianji.jianji_mobile

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.WindowManager
import io.flutter.embedding.android.FlutterFragmentActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

// Round29 A1：FlutterActivity → FlutterFragmentActivity（local_auth 生物识别的硬要求）
class MainActivity : FlutterFragmentActivity() {
    // 速记 widget 深链（jianji://quick）暂存：Dart 侧经 jianji/intent consumeQuick 消费
    private var pendingQuick = false
    // Round49：「语音速记」磁贴的 record=1（点开即录）——与 pendingQuick 同时置位，经 consumeQuickRecord 取走
    private var pendingQuickRecord = false
    // Round42：最近笔记组件条目深链（jianji://note/<id>）暂存，consumeNote 消费
    private var pendingNoteId: String? = null
    // Round49：App 已在前台时收到意图，主动通知 Dart 消费（不等生命周期事件）
    private var intentChannel: MethodChannel? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        // 应用内升级：查询/引导「安装未知应用」授权（Manifest 已声明 REQUEST_INSTALL_PACKAGES
        // 后系统设置里才有简记的开关；open_filex 拉起前先确认，避免安装 intent 被静默吞）
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "jianji/install")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "canInstall" -> result.success(packageManager.canRequestPackageInstalls())
                    "openInstallSettings" -> {
                        try {
                            startActivity(
                                Intent(
                                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.parse("package:$packageName")
                                )
                            )
                            result.success(true)
                        } catch (e: Exception) {
                            result.success(false)
                        }
                    }
                    else -> result.notImplemented()
                }
            }
        // Round29 A1：速记 widget 深链通道
        intentChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "jianji/intent")
        intentChannel?.setMethodCallHandler { call, result ->
                when (call.method) {
                    "consumeQuick" -> {
                        val hit = pendingQuick
                        pendingQuick = false
                        result.success(hit)
                    }
                    "consumeQuickRecord" -> {
                        val hit = pendingQuickRecord
                        pendingQuickRecord = false
                        result.success(hit)
                    }
                    "consumeNote" -> {
                        val id = pendingNoteId
                        pendingNoteId = null
                        result.success(id)
                    }
                    else -> result.notImplemented()
                }
            }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // FLAG_SECURE：任务缩略图/最近任务不渲染笔记内容（副作用：本 App 内系统截屏也被禁）
        window.setFlags(
            WindowManager.LayoutParams.FLAG_SECURE,
            WindowManager.LayoutParams.FLAG_SECURE,
        )
        consumeQuickDeepLink(intent)
        consumeNoteDeepLink(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        consumeQuickDeepLink(intent)
        consumeNoteDeepLink(intent)
        // App 已在前台时，Dart 侧不能指望一定有 resumed 生命周期事件来触发消费
        //（本次模拟器上 resumed 都到了，但那是窗口焦点变化的副产物，不该依赖）——
        // 有新的待处理意图就主动通知一声，与生命周期触发发重了也无妨（消费是幂等的）。
        if (pendingQuick || pendingNoteId != null) intentChannel?.invokeMethod("pendingIntent", null)
    }

    private fun consumeQuickDeepLink(intent: Intent?) {
        // jianji://quick（记一笔）与 jianji://quick?record=1（语音速记）都是速记入口。
        // record 每次按本次深链赋值而非只置真：上一次没被取走的旧标记不会让下一次「记一笔」误开录。
        val uri = intent?.data ?: return
        if (uri.scheme == "jianji" && uri.host == "quick" && uri.path.isNullOrEmpty()) {
            pendingQuick = true
            pendingQuickRecord = uri.getQueryParameter("record") == "1"
        }
    }

    private fun consumeNoteDeepLink(intent: Intent?) {
        val s = intent?.dataString ?: return
        if (s.startsWith("jianji://note/")) pendingNoteId = s.removePrefix("jianji://note/")
    }

    override fun onStop() {
        super.onStop()
        // Round42：退后台即刷新最近笔记 widget（用户回桌面看到的列表与 App 内一致）
        runCatching {
            val manager = AppWidgetManager.getInstance(this)
            val ids = manager.getAppWidgetIds(
                ComponentName(this, RecentNotesWidgetProvider::class.java)
            )
            for (id in ids) {
                manager.notifyAppWidgetViewDataChanged(id, R.id.recent_list)
            }
        }
    }

    companion object {
        const val QUICK_URI = "jianji://quick"
        /** Round49：语音速记磁贴深链——速记浮层点开即录 */
        const val QUICK_RECORD_URI = "jianji://quick?record=1"
    }
}
