package com.cyberworker.phone

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.net.Uri
import android.os.Build
import android.util.Base64
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.app.RemoteInput
import androidx.core.content.FileProvider
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import java.io.File

/** 通知栏里和助手的对话：所有消息在一条通知里往下排，最后一个没答的提问带着按钮，下面能直接回话。 */
class Inbox(private val context: Context) {
    data class Button(val label: String, val reply: String)
    private data class Line(val text: String, val at: Long, val mine: Boolean, val run: String = "", val image: Uri? = null)

    private val manager = NotificationManagerCompat.from(context)
    private val lines = ArrayDeque<Line>()
    private var asking = ""                       // 按钮是哪件事的
    private var buttons = emptyList<Button>()
    private var who = person("助手", "🤖")
    private val you = Person.Builder().setName("你").build()

    init {
        val all = context.getSystemService(NotificationManager::class.java)
        all.createNotificationChannel(NotificationChannel(MESSAGES, "助手的消息", NotificationManager.IMPORTANCE_HIGH))
        all.createNotificationChannel(NotificationChannel(LINK, "和电脑的连接", NotificationManager.IMPORTANCE_MIN).apply { setShowBadge(false) })
    }

    fun setAssistant(name: String, face: String) { who = person(name, face) }

    // ---------- 消息 ----------
    fun add(text: String, run: String, choices: List<Button>, image: File?) {
        val at = System.currentTimeMillis()
        if (text.isNotEmpty()) lines += Line(text, at, false, run)
        image?.let { lines += Line("图片", at, false, run, FileProvider.getUriForFile(context, "${context.packageName}.files", it)) }
        while (lines.size > KEEP) lines.removeFirst()
        asking = run
        buttons = choices
        post(alert = true)
    }

    /** 在通知上答了：写上你说的话，按钮收掉。 */
    fun answered(text: String) {
        lines += Line(text, System.currentTimeMillis(), true)
        asking = ""
        buttons = emptyList()
        post(alert = false)
    }

    fun failed(why: String) {
        lines += Line(why, System.currentTimeMillis(), false)
        post(alert = true)
    }

    /** 这个问题在别处答过了：收掉它；没有别的消息就整条收掉。 */
    fun gone(run: String) {
        if (!lines.removeAll { it.run == run }) return
        if (asking == run) { asking = ""; buttons = emptyList() }
        if (lines.none { !it.mine }) clear() else post(alert = false)
    }

    fun clear() {
        lines.clear()
        asking = ""
        buttons = emptyList()
        manager.cancel(MESSAGE_ID)
    }

    /** 没解锁时按了按钮：原样再摆一遍（系统会停在「正在发送」）。 */
    fun again() { if (lines.isNotEmpty()) post(alert = false) }

    @SuppressLint("MissingPermission")  // 没给权限时系统不显示，不会出错
    private fun post(alert: Boolean) {
        shortcut()
        val style = NotificationCompat.MessagingStyle(you)
        for (l in lines) style.addMessage(NotificationCompat.MessagingStyle.Message(l.text, l.at, if (l.mine) null else who)
            .also { m -> l.image?.let { m.setData("image/*", it) } })
        val note = NotificationCompat.Builder(context, MESSAGES).setSmallIcon(R.drawable.ic_note).setColor(context.getColor(R.color.accent))
            .setStyle(style).setShortcutId(SHORTCUT).setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setOnlyAlertOnce(!alert).setSilent(!alert)
            .setAutoCancel(true).setContentIntent(open()).setDeleteIntent(service(NoticeService.CLEARED, 1, false))
        // 按钮和回话都能让电脑动手：锁着屏要先解锁
        buttons.forEachIndexed { i, b ->
            note.addAction(NotificationCompat.Action.Builder(0, b.label, service(NoticeService.REPLY, 10 + i, false) {
                putExtra(NoticeService.TEXT, b.reply).putExtra(NoticeService.SHOWN, b.label).putExtra(NoticeService.RUN, asking)
            }).setAuthenticationRequired(true).build())
        }
        if (buttons.size < 3) note.addAction(NotificationCompat.Action.Builder(0, "回复", service(NoticeService.REPLY, 2, true) { putExtra(NoticeService.RUN, asking) })
            .addRemoteInput(RemoteInput.Builder(NoticeService.TEXT).setLabel("回一句").build())
            .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_REPLY).setAllowGeneratedReplies(false).setAuthenticationRequired(true).build())
        runCatching { manager.notify(MESSAGE_ID, note.build()) }
    }

    // ---------- 一直挂着的那条 ----------
    fun ongoing(text: String) = NotificationCompat.Builder(context, LINK).setSmallIcon(R.drawable.ic_note).setColor(context.getColor(R.color.accent))
        .setContentTitle(text).setOngoing(true).setSilent(true).setContentIntent(open())
        .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_DEFERRED).build()

    @SuppressLint("MissingPermission")
    fun link(text: String) { runCatching { manager.notify(LINK_ID, ongoing(text)) } }

    // ---------- 零件 ----------
    private fun open() = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)

    private fun service(action: String, code: Int, mutable: Boolean, fill: Intent.() -> Unit = {}): PendingIntent {
        val intent = Intent(context, NoticeService::class.java).setAction(action).apply(fill)
        val kind = if (mutable && Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else if (mutable) 0 else PendingIntent.FLAG_IMMUTABLE
        return PendingIntent.getForegroundService(context, code, intent, PendingIntent.FLAG_UPDATE_CURRENT or kind)
    }

    private fun shortcut() = runCatching {  // 有它，系统才按「对话」摆：头像在左边、排在最上面
        ShortcutManagerCompat.pushDynamicShortcut(context, ShortcutInfoCompat.Builder(context, SHORTCUT).setShortLabel(who.name ?: "助手")
            .setPerson(who).setIcon(who.icon).setLongLived(true).setIntent(Intent(context, MainActivity::class.java).setAction(Intent.ACTION_MAIN)).build())
    }

    private fun person(name: String, face: String) = Person.Builder().setName(name).setKey(SHORTCUT).setIcon(IconCompat.createWithBitmap(portrait(face))).build()

    /** 头像：自己传的图，或者一个表情；和聊天里一样是圆的。 */
    private fun portrait(face: String): Bitmap {
        val side = 216
        val out = Bitmap.createBitmap(side, side, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out).apply {
            clipPath(Path().apply { addCircle(side / 2f, side / 2f, side / 2f, Path.Direction.CW) })
            drawColor(context.getColor(R.color.card2))
        }
        val photo = face.takeIf { it.startsWith("data:") }?.substringAfter(',')
            ?.let { runCatching { Base64.decode(it, Base64.DEFAULT) }.getOrNull() }?.let { BitmapFactory.decodeByteArray(it, 0, it.size) }
        if (photo != null) {
            canvas.drawBitmap(photo, null, android.graphics.Rect(0, 0, side, side), Paint(Paint.FILTER_BITMAP_FLAG))
            return out
        }
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = side * .6f; textAlign = Paint.Align.CENTER }
        canvas.drawText(if (face.startsWith("data:")) "🤖" else face, side / 2f, side / 2f - (paint.ascent() + paint.descent()) / 2, paint)
        return out
    }

    companion object {
        const val LINK_ID = 1
        private const val MESSAGE_ID = 2
        private const val MESSAGES = "messages"
        private const val LINK = "link"
        private const val SHORTCUT = "assistant"
        private const val KEEP = 8
        val TYPE = if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE else 0
    }
}
