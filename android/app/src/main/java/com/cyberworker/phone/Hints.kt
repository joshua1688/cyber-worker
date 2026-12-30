package com.cyberworker.phone

import android.Manifest
import android.content.ClipboardManager
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.database.ContentObserver
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.view.textclassifier.TextClassifier
import android.webkit.WebResourceResponse
import java.util.concurrent.Executors

/** 一段字里的第一个网址；分享出来的字常常是「【标题】 https://…」。 */
fun firstLink(text: String): String? =
    Regex("""https?://[^\s　-〿一-鿿＀-￯<>"']+""", RegexOption.IGNORE_CASE).find(text)?.value
        ?.trimEnd('.', ',', ';', ':', '!', '?', ')', ']', '}')?.takeIf { it.substringAfter("://").length > 3 }

/** 是不是截图：各家手机的文件夹和文件名写法不一样。 */
fun isScreenshot(folder: String, name: String): Boolean =
    listOf("screenshot", "screen_shot", "截屏", "截图").any { it in folder.lowercase() || it in name.lowercase() }

/** 刚截的图、刚复制的链接：告诉网页去提示「你可能要发送的…」。每个只提示一次；offer 回 true = 提示出来了。 */
class Hints(private val context: Context, private val offer: (String, (Boolean) -> Unit) -> Unit) {
    private val prefs = context.getSharedPreferences("hints", Context.MODE_PRIVATE)
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val clipboard = context.getSystemService(ClipboardManager::class.java)
    @Volatile private var offered = 0L  // 网页能取的只有刚提示的那一张
    private var watching = false
    private var ready = false

    private val album = object : ContentObserver(main) {
        override fun onChange(self: Boolean) { main.removeCallbacks(look); main.postDelayed(look, 400) }
    }
    private val look = Runnable { screenshot() }
    private val copied = ClipboardManager.OnPrimaryClipChangedListener { markSeen() }  // App 开着时复制的：就是从聊天里复制的

    val permission = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
    val allowed get() = context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
    var asked: Boolean get() = prefs.getBoolean("asked", false); set(x) = prefs.edit().putBoolean("asked", x).apply()

    /** 网页画好了 / App 回到眼前（有焦点，才读得到剪贴板）。 */
    fun pageReady(on: Boolean) { ready = on; if (on && watching) check() }

    fun start() {
        if (!watching) {
            watching = true
            clipboard.addPrimaryClipChangedListener(copied)
            if (allowed) context.contentResolver.registerContentObserver(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, true, album)
        }
        if (ready) check()
    }

    fun stop() {
        if (!watching) return
        watching = false
        main.removeCallbacksAndMessages(null)
        clipboard.removePrimaryClipChangedListener(copied)
        context.contentResolver.unregisterContentObserver(album)
    }

    fun close() { stop(); worker.shutdownNow() }

    private fun check() { link(true); screenshot() }

    // ---------- 截图 ----------
    private fun screenshot() {
        if (!ready || !watching || !allowed) return
        worker.execute {
            val id = runCatching { newest() }.getOrNull() ?: return@execute
            main.post {
                if (!watching) return@post
                offered = id
                offer("window.cwShot && cwShot($id)") { shown -> if (shown) prefs.edit().putLong("shot", id).apply() }
            }
        }
    }

    private fun newest(): Long? {
        val where = if (Build.VERSION.SDK_INT >= 29) MediaStore.Images.Media.RELATIVE_PATH else MediaStore.Images.Media.DATA
        val since = System.currentTimeMillis() / 1000 - FRESH_S
        context.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
            arrayOf(MediaStore.Images.Media._ID, where, MediaStore.Images.Media.DISPLAY_NAME),
            "${MediaStore.Images.Media.DATE_ADDED} >= ?", arrayOf("$since"), "${MediaStore.Images.Media.DATE_ADDED} DESC")?.use { rows ->
            while (rows.moveToNext()) {
                if (!isScreenshot(rows.getString(1).orEmpty(), rows.getString(2).orEmpty())) continue
                return rows.getLong(0).takeIf { it > prefs.getLong("shot", 0) }
            }
        }
        return null
    }

    /** 网页来取刚提示的那张；别的编号不给。 */
    fun image(path: String): WebResourceResponse? {
        val id = path.removePrefix(PATH).toLongOrNull()?.takeIf { it == offered && it != 0L } ?: return null
        val uri: Uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id)
        val stream = runCatching { context.contentResolver.openInputStream(uri) }.getOrNull() ?: return null
        return WebResourceResponse(context.contentResolver.getType(uri) ?: "image/png", null, stream)
    }

    // ---------- 链接 ----------
    /** 先只看说明（不惊动系统的「已粘贴」提示），像是刚复制的网址才真的去读。 */
    private fun link(first: Boolean) {
        if (!ready || !watching) return
        val about = runCatching { clipboard.primaryClipDescription }.getOrNull() ?: return
        val at = about.timestamp
        if (at <= prefs.getLong("clip", 0) || System.currentTimeMillis() - at > FRESH_S * 1000 || !about.hasMimeType("text/*")) return
        if (Build.VERSION.SDK_INT >= 31) {
            if (about.classificationStatus != android.content.ClipDescription.CLASSIFICATION_COMPLETE) {
                if (first) main.postDelayed({ link(false) }, 600)
                return
            }
            if (about.getConfidenceScore(TextClassifier.TYPE_URL) < .3f) return
        }
        val text = runCatching { clipboard.primaryClip?.getItemAt(0)?.text?.toString() }.getOrNull()
        val url = text?.let(::firstLink) ?: return markSeen()
        offer("window.cwLink && cwLink(${org.json.JSONObject.quote(url)})") { shown -> if (shown) prefs.edit().putLong("clip", at).apply() }
    }

    private fun markSeen() {
        runCatching { clipboard.primaryClipDescription }.getOrNull()?.let { prefs.edit().putLong("clip", it.timestamp).apply() }
    }

    companion object {
        const val PATH = "/__shot/"
        private const val FRESH_S = 180L  // 三分钟内的才算「刚」
    }
}
