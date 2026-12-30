package com.cyberworker.phone

import android.app.KeyguardManager
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.widget.Toast
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.util.concurrent.Executors
import kotlin.concurrent.thread
import org.json.JSONObject

/** 一条推送（电脑那边 infra/notify/phone.py 的一行）。 */
data class Notice(val id: Long, val text: String, val run: String, val image: Boolean, val buttons: List<Inbox.Button>, val gone: String) {
    companion object {
        fun parse(o: JSONObject): Notice {
            val all = o.optJSONArray("buttons")
            return Notice(o.getLong("id"), o.optString("text"), o.optString("run"), o.optBoolean("image"),
                List(all?.length() ?: 0) { i -> all!!.getJSONObject(i).let { Inbox.Button(it.getString("label"), it.getString("reply")) } }, o.optString("gone"))
        }
    }
}

/** 断了以后隔多久再连：越来越久，到两分钟为止。 */
fun retryAfter(fails: Int): Long = (2000L shl (fails - 1).coerceIn(0, 6)).coerceAtMost(120_000L)

/**
 * 后台提醒：App 不在眼前时，和电脑之间留一条连接，有事就弹通知（做完了、有事问你、等你审核），通知上能直接点、直接回。
 * 不走谷歌推送（国内多半用不了），只在 Wi-Fi 上连；没有 Wi-Fi 时等系统叫醒，不轮询。
 */
class NoticeService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val sender = Executors.newSingleThreadExecutor()
    private val bell = Object()
    private lateinit var inbox: Inbox
    private lateinit var store: ComputerStore
    private lateinit var prefs: NoticePrefs
    @Volatile private var alive = true
    @Volatile private var wifi = false
    @Volatile private var woken = false
    @Volatile private var line: HttpURLConnection? = null
    private var finder: Finder? = null
    private var loop: Thread? = null

    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) { wifi = true; wake() }
        override fun onLost(network: Network) { wifi = false; drop() }
    }

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        inbox = Inbox(this)
        store = ComputerStore(this)
        prefs = NoticePrefs(this)
        inbox.setAssistant(prefs.name, prefs.face)
        running = this
        getSystemService(ConnectivityManager::class.java).registerNetworkCallback(
            NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build(), network)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        runCatching { ServiceCompat.startForeground(this, Inbox.LINK_ID, inbox.ongoing("有事会提醒你"), Inbox.TYPE) }
            .onFailure { stopSelf(); return START_NOT_STICKY }
        if (store.load() == null || !prefs.on) { stopSelf(); return START_NOT_STICKY }
        when (intent?.action) {
            CLEARED -> inbox.clear()
            REPLY -> reply(intent)
        }
        if (loop == null) loop = thread(name = "notices") { work() }
        return START_STICKY
    }

    override fun onDestroy() {
        alive = false
        running = null
        runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(network) }
        finder?.stop()
        wake()
        drop()
        sender.shutdown()
        super.onDestroy()
    }

    // ---------- 一直连着 ----------
    private fun work() {
        var fails = 0
        while (alive) {
            val c = store.load() ?: break
            if (!wifi) { pause(0); continue }
            val got = runCatching { listen(c) { fails = 0; main.post(::stopFinding) } }
            if (got.exceptionOrNull() is Revoked) break
            if (!alive) return
            fails++
            if (fails >= 2) { inbox.link("没找到电脑，找到了自己连上"); main.post { find(c) } }
            pause(retryAfter(fails))
        }
        if (alive) main.post { stopSelf() }
    }

    private class Revoked : IOException()

    private fun listen(c: Computer, connected: () -> Unit) {
        val http = PinnedHttp.get(c, "/api/phone/notices?after=${prefs.last(c)}").apply { readTimeout = SILENCE }
        line = http
        try {
            if (http.responseCode == HttpURLConnection.HTTP_UNAUTHORIZED) throw Revoked()
            if (http.responseCode != 200) throw IOException("HTTP ${http.responseCode}")
            http.inputStream.bufferedReader().useLines { all ->
                for (l in all) {
                    if (!alive) return
                    if (l.isBlank()) continue
                    val o = JSONObject(l)
                    o.optJSONObject("hello")?.let { me ->
                        prefs.name = me.getString("name")
                        prefs.face = me.getString("face")
                        inbox.setAssistant(prefs.name, prefs.face)
                        inbox.link("连着「${c.name}」，有事会提醒你")
                        connected()
                    } ?: awake { show(c, Notice.parse(o)) }
                    prefs.setLast(c, o.getLong("id"))
                }
            }
        } finally {
            line = null
            http.disconnect()
        }
    }

    private fun show(c: Computer, n: Notice) {
        if (n.gone.isNotEmpty()) return main.run { post { inbox.gone(n.gone) } }
        if (MainActivity.visible) return  // 正看着聊天：那边已经有了
        val image = if (n.image) runCatching { download(c, n.id) }.getOrNull() else null
        main.post { inbox.add(n.text, n.run, n.buttons, image) }
    }

    private fun download(c: Computer, id: Long): File {
        val folder = File(cacheDir, "notices").apply { mkdirs() }
        folder.listFiles()?.sortedByDescending { it.lastModified() }?.drop(PICTURES)?.forEach { it.delete() }
        val http = PinnedHttp.get(c, "/api/phone/image/$id")
        try {
            if (http.responseCode != 200) throw IOException("HTTP ${http.responseCode}")
            return File(folder, "$id").also { f -> f.outputStream().use { http.inputStream.copyTo(it) } }
        } finally {
            http.disconnect()
        }
    }

    /** 屏幕关着时收到的：撑到通知弹出来，别又睡过去。 */
    private fun awake(body: () -> Unit) {
        val lock = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cyberworker:notice")
        lock.acquire(15_000)
        try { body() } finally { if (lock.isHeld) lock.release() }
    }

    private fun pause(ms: Long) = synchronized(bell) {
        if (!woken && alive) bell.wait(ms)  // 0 = 一直等到有 Wi-Fi
        woken = false
    }
    private fun wake() = synchronized(bell) { woken = true; bell.notifyAll() }
    private fun drop() { line?.let { l -> thread { runCatching { l.disconnect() } } } }

    // ---------- 电脑换了地址 ----------
    private fun find(c: Computer) {
        if (finder != null || !alive) return
        finder = Finder(this, c.fingerprint) { host, port ->
            val moved = c.copy(host = host, port = port)
            if (store.load() == c && moved != c) sender.execute {
                if (PinnedHttp.reach(moved) == Reach.OK && store.load() == c) { store.save(moved); wake() }
            }
        }.also { it.start() }
        main.postDelayed(::stopFinding, FIND_MS)
    }

    private fun stopFinding() { finder?.stop(); finder = null }

    // ---------- 在通知上回话 ----------
    private fun reply(intent: Intent) {
        val typed = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(TEXT)?.toString()
        val text = (typed ?: intent.getStringExtra(TEXT)).orEmpty().trim()
        val c = store.load() ?: return
        if (text.isEmpty()) return inbox.again()
        if (getSystemService(KeyguardManager::class.java).isDeviceLocked) {  // 安卓 12 以前系统不拦
            Toast.makeText(this, "先解锁手机再回", Toast.LENGTH_SHORT).show()
            return inbox.again()
        }
        inbox.answered(intent.getStringExtra(SHOWN) ?: text)
        val run = intent.getStringExtra(RUN).orEmpty()
        sender.execute {
            val code = runCatching { PinnedHttp.post(c, "/api/phone/reply", JSONObject().put("text", text).put("run", run)) }.getOrDefault(0)
            if (code != 200) main.post { inbox.failed(if (code == HttpURLConnection.HTTP_CONFLICT) "这个问题已经答过了" else "刚才那句没发出去，电脑没连上") }
        }
    }

    companion object {
        const val REPLY = "reply"
        const val CLEARED = "cleared"
        const val TEXT = "text"
        const val SHOWN = "shown"
        const val RUN = "run"
        private const val SILENCE = 120_000  // 电脑每 45 秒报一次平安：这么久没动静就是断了
        private const val FIND_MS = 15_000L
        private const val PICTURES = 10
        @Volatile private var running: NoticeService? = null

        /** 开着就起来，关了、没配对就停。 */
        fun sync(context: Context) {
            val intent = Intent(context, NoticeService::class.java)
            if (ComputerStore(context).load() != null && NoticePrefs(context).on && NotificationManagerCompat.from(context).areNotificationsEnabled())
                runCatching { ContextCompat.startForegroundService(context, intent) }
            else context.stopService(intent)
        }

        /** 打开了 App：通知里的都看到了。 */
        fun seen() { running?.inbox?.clear() }
    }
}

/** 手机重启、App 更新以后接着提醒。 */
class StartReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action in listOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED)) NoticeService.sync(context)
    }
}

class NoticePrefs(context: Context) {
    private val prefs = context.getSharedPreferences("notices", Context.MODE_PRIVATE)
    var on: Boolean get() = prefs.getBoolean("on", false); set(x) = prefs.edit().putBoolean("on", x).apply()
    var asked: Boolean get() = prefs.getBoolean("asked", false); set(x) = prefs.edit().putBoolean("asked", x).apply()
    var name: String get() = prefs.getString("name", null) ?: "助手"; set(x) = prefs.edit().putString("name", x).apply()
    var face: String get() = prefs.getString("face", null) ?: "🤖"; set(x) = prefs.edit().putString("face", x).apply()
    /** 取到哪条了；换了一台电脑就从头记。 */
    fun last(c: Computer): Long = if (prefs.getString("of", "") == c.fingerprint) prefs.getLong("last", 0) else 0
    fun setLast(c: Computer, id: Long) = prefs.edit().putString("of", c.fingerprint).putLong("last", id).apply()
}
