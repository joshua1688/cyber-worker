package com.cyberworker.phone

import android.content.ActivityNotFoundException
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import androidx.annotation.RequiresApi
import androidx.core.content.FileProvider
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * 「存到手机」：从配对的电脑下载，视频和图片进系统相册（「CyberWorker」相簿），别的进「下载」。
 * 证书是自签的，系统下载器不认，所以自己下；一次下一个，没下完的不留半截。
 * 存没存过每次都去系统里查（文件名和大小对得上），用户在相册里删了就算没存过。
 */
class Saver(private val context: Context, private val step: (id: String, pct: Int, error: String?) -> Unit) {
    private val worker = Executors.newSingleThreadExecutor()

    private val stopped = ConcurrentHashMap.newKeySet<String>()
    private val places = context.getSharedPreferences("saved", Context.MODE_PRIVATE)  // 系统可能改文件名（太长、重名），记下存到了哪

    fun save(c: Computer, id: String, path: String, name: String) = worker.execute {
        if (stopped.remove(id)) return@execute
        try {
            copy(c, path, name, { stopped.contains(id) }) { step(id, it, null) }
            step(id, 100, null)
        } catch (_: IOException) {
            if (!stopped.contains(id)) step(id, -1, "没存成：和电脑断开了，或者手机空间不够")
        } catch (_: SecurityException) {
            step(id, -1, "没存成：手机不让写文件")
        } finally {
            stopped.remove(id)
        }
    }

    fun stop(id: String) { stopped.add(id) }

    // ---------- 存过的 ----------
    private class Kept(val uri: Uri, val name: String, val bytes: Long)

    fun kept(files: List<Pair<String, Long>>): List<Boolean> = all().let { have -> files.map { (name, bytes) -> match(have, name, bytes) != null } }

    /** 直接用手机的相册打开，相册开不了才让系统列出能开的应用；已经删了、没有能开的就回 false。 */
    fun open(from: Context, name: String, bytes: Long): Boolean {
        val one = match(all(), name, bytes) ?: return false
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(one.uri, mimeOf(one.name)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        return (galleries() + null).any { app ->
            try { from.startActivity(Intent(view).setPackage(app)); true } catch (_: ActivityNotFoundException) { false }
        }
    }

    /** 装着的相册应用，系统自带的在前。 */
    private fun galleries(): List<String> =
        context.packageManager.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_APP_GALLERY), 0)
            .map { it.activityInfo }.sortedByDescending { it.applicationInfo.flags and ApplicationInfo.FLAG_SYSTEM }.map { it.packageName }.distinct()

    private fun match(have: List<Kept>, name: String, bytes: Long): Kept? {
        val clean = cleanName(name)
        val place = places.getString(clean, null)
        return have.filter { bytes <= 0 || it.bytes == bytes }.firstOrNull { it.uri.toString() == place || sameFile(it.name, clean) }
    }

    private fun all(): List<Kept> {
        if (Build.VERSION.SDK_INT < 29) {
            return Shelf.entries.map { it.folder }.flatMap { context.getExternalFilesDir(it)?.listFiles()?.toList().orEmpty() }
                .map { Kept(FileProvider.getUriForFile(context, "${context.packageName}.files", it), it.name, it.length()) }
        }
        val columns = arrayOf(MediaStore.MediaColumns._ID, MediaStore.MediaColumns.DISPLAY_NAME, MediaStore.MediaColumns.SIZE)
        val where = "${MediaStore.MediaColumns.IS_PENDING} = 0 AND ${MediaStore.MediaColumns.OWNER_PACKAGE_NAME} = ?"
        return Shelf.entries.map { it.table() }.flatMap { table ->
            context.contentResolver.query(table, columns, where, arrayOf(context.packageName), null)?.use { row ->
                buildList { while (row.moveToNext()) add(Kept(ContentUris.withAppendedId(table, row.getLong(0)), row.getString(1).orEmpty(), row.getLong(2))) }
            }.orEmpty()
        }
    }

    fun close() = worker.shutdownNow()

    private fun copy(c: Computer, path: String, name: String, stop: () -> Boolean, progress: (Int) -> Unit) {
        val http = PinnedHttp.get(c, path)
        try {
            if (http.responseCode != 200) throw IOException("HTTP ${http.responseCode}")
            val total = http.contentLengthLong
            into(name) { out ->
                http.inputStream.use { from ->
                    val buffer = ByteArray(1 shl 18)
                    var done = 0L
                    var said = 0
                    while (true) {
                        if (stop()) throw IOException("stopped")
                        val n = from.read(buffer)
                        if (n < 0) break
                        out.write(buffer, 0, n)
                        done += n
                        val pct = if (total > 0) (done * 100 / total).toInt().coerceAtMost(99) else 0
                        if (pct != said) { said = pct; progress(pct) }
                    }
                    if (total > 0 && done != total) throw IOException("cut off")
                }
            }
        } finally {
            http.disconnect()
        }
    }

    private fun into(name: String, write: (OutputStream) -> Unit) {
        val clean = cleanName(name)
        val mime = mimeOf(clean)
        val shelf = Shelf.of(mime)
        if (Build.VERSION.SDK_INT < 29) {  // 老系统：App 自己的外部目录，不用要存储权限
            val folder = context.getExternalFilesDir(shelf.folder) ?: throw IOException("no storage")
            val file = File(folder, clean)
            try { file.outputStream().use(write) } catch (e: IOException) { file.delete(); throw e }
            return
        }
        val row = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, clean)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, "${shelf.shared}/$ALBUM")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri: Uri = context.contentResolver.insert(shelf.table(), row) ?: throw IOException("no storage")
        try {
            (context.contentResolver.openOutputStream(uri) ?: throw IOException("no storage")).use(write)
            context.contentResolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
            places.edit().putString(clean, uri.toString()).apply()
        } catch (e: IOException) {
            context.contentResolver.delete(uri, null, null)
            throw e
        }
    }
}

/**
 * 存到系统的哪一处：影片、图片同在 DCIM 下的一个相簿（Android 10 的 Pictures 不收视频），别的放「下载」。
 * folder 是老系统上 App 自己目录里的分类，shared 是公共目录。
 */
private enum class Shelf(val folder: String, val shared: String) {
    MOVIES(Environment.DIRECTORY_MOVIES, Environment.DIRECTORY_DCIM),
    PICTURES(Environment.DIRECTORY_PICTURES, Environment.DIRECTORY_DCIM),
    DOWNLOADS(Environment.DIRECTORY_DOWNLOADS, Environment.DIRECTORY_DOWNLOADS);

    @RequiresApi(29)
    fun table(): Uri = when (this) {
        MOVIES -> MediaStore.Video.Media.EXTERNAL_CONTENT_URI
        PICTURES -> MediaStore.Images.Media.EXTERNAL_CONTENT_URI
        DOWNLOADS -> MediaStore.Downloads.EXTERNAL_CONTENT_URI
    }

    companion object {
        fun of(mime: String) = when {
            mime.startsWith("video/") -> MOVIES
            mime.startsWith("image/") -> PICTURES
            else -> DOWNLOADS
        }
    }
}

private fun mimeOf(name: String) =
    MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"

/** 文件名里系统不认的字换成空格，太长的截短（后缀留着）。 */
internal fun cleanName(name: String): String {
    val plain = name.replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), " ").trim().ifEmpty { "video.mp4" }
    if (plain.length <= NAME_MAX) return plain
    val ext = plain.substringAfterLast('.', "").takeIf { it.length in 1..5 }?.let { ".$it" }.orEmpty()
    return plain.take(NAME_MAX - ext.length).trim() + ext
}

/** 重名时系统会在后面加「 (1)」，也算同一个。 */
internal fun sameFile(found: String, wanted: String): Boolean =
    found == wanted || found.replace(Regex(" \\(\\d+\\)(?=(\\.[^.]*)?$)"), "") == wanted

/** 手机上的文件夹名，相册里显示成相簿名；和电脑往手机放图片用的相簿同名（adb.MEDIA_DIR）。 */
private const val ALBUM = "CyberWorker"

private const val NAME_MAX = 120
