package com.cyberworker.phone

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.view.KeyEvent
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.LinearLayout
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.FileProvider
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.File
import java.util.concurrent.Executors
import org.json.JSONArray
import org.json.JSONObject

/**
 * 薄壳：没配对 → 欢迎页和扫码；配过对 → 用网页视图打开电脑上的助手页（/m），界面全在电脑那边。
 * 壳子只管配对、认证书、电脑换地址时找回来。
 */
class MainActivity : ComponentActivity() {
    private lateinit var root: FrameLayout
    private lateinit var store: ComputerStore
    private var computer: Computer? = null
    private var web: WebView? = null
    private var finder: Finder? = null
    private var shown = Screen.NONE
    private var draw: (() -> View)? = null  // 没连上时的画面怎么画：换外观时重画
    private var painted = true  // 现在画的是深色
    private var dimmed = false  // 在看直播：整屏黑底
    private var checking = false
    private val worker = Executors.newSingleThreadExecutor()
    private val scan = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { got ->
        got.data?.getStringExtra(ScanActivity.EXTRA)?.let(Invite::parse)?.let(::pair)
    }

    private lateinit var saver: Saver
    private var picked: ValueCallback<Array<Uri>>? = null  // 网页在等用户选的文件
    private var shot: Uri? = null
    private val video by lazy { FullVideo(this, { web }, ::rest) }
    private val levels by lazy { Levels(this) }
    private var turning = false  // 网页在横着看直播
    private val pick = registerForActivityResult(ActivityResultContracts.GetMultipleContents()) { give(it) }
    private val album = registerForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { give(it) }
    private val camera = registerForActivityResult(ActivityResultContracts.TakePicture()) { ok -> give(if (ok) listOfNotNull(shot) else emptyList()) }
    private val askCamera = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) takePhoto() else give(emptyList()) }

    private lateinit var hints: Hints
    private lateinit var notices: NoticePrefs
    private var wantsMic: PermissionRequest? = null  // 网页在等麦克风
    private val askMic = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> giveMic(ok) }
    private val askPhotos = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) { hints.stop(); hints.start() } }
    private val askNotices = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> setNotices(ok) }

    private enum class Screen { NONE, WELCOME, BUSY, CHAT, OFFLINE }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        wearLook()
        painted = dark
        root = FrameLayout(this).apply { setBackgroundColor(getColor(R.color.bg)) }
        setContentView(root, fill())
        fitInsets(root) { video.showing }  // 全屏时状态栏收起：底下的聊天页别跟着重新排
        rest()
        store = ComputerStore(this)
        saver = Saver(applicationContext) { id, pct, error -> runOnUiThread { saved(id, pct, error) } }
        hints = Hints(applicationContext) { script, shown -> web?.evaluateJavascript(script) { shown(it == "true") } ?: shown(false) }
        notices = NoticePrefs(this)
        computer = store.load()
        NoticeService.sync(this)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() = back()
        })
        if (computer == null) welcome() else chat()
        if (state == null) opened(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        opened(intent)
    }

    /** 从链接打开的：任何网页都能发这种链接，所以先问一句再连。 */
    private fun opened(intent: Intent) {
        val invite = intent.data?.takeIf { it.scheme == "cyberworker" }?.getQueryParameter("u")?.let(Invite::parse) ?: return
        android.app.AlertDialog.Builder(this).setTitle("连上这台电脑？")
            .setMessage("刚才扫的是你自己电脑上的码，再点连接" + (computer?.let { "。现在连着的「${it.name}」会换掉" } ?: ""))
            .setPositiveButton("连接") { _, _ -> pair(invite) }.setNegativeButton("不连", null).show()
    }

    override fun onConfigurationChanged(now: Configuration) {
        super.onConfigurationChanged(now)
        wearLook()
        repaint()
    }

    /** 换了深浅：底色、状态栏图标、没连上时的画面一起换；助手页的颜色由网页自己换。 */
    private fun repaint() {
        root.setBackgroundColor(if (dimmed) Color.BLACK else getColor(R.color.bg))
        barIcons(light = dimmed || dark)
        if (painted == dark) return
        painted = dark
        web?.setBackgroundColor(getColor(R.color.bg))
        web?.evaluateJavascript("window.cwLook && cwLook()", null)
        draw?.let { show(shown, it) }
    }

    override fun onResume() {
        super.onResume()
        web?.onResume()
        visible = true
        NoticeService.seen()
        computer?.let { now -> store.load()?.takeIf { it != now }?.let { computer = it; chat() } }  // 后台提醒那边找到了电脑的新地址
        if (computer != null && (shown == Screen.CHAT || shown == Screen.OFFLINE)) check()
    }

    /** 全屏时返回键先到网页那里，会直接收起、来不及转：在这儿先接住。 */
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode != KeyEvent.KEYCODE_BACK || !video.showing) return super.dispatchKeyEvent(event)
        if (event.action == KeyEvent.ACTION_UP) leaveVideo()
        return true
    }

    override fun onWindowFocusChanged(focused: Boolean) {
        super.onWindowFocusChanged(focused)
        if (focused) hints.start()  // 有焦点才读得到剪贴板
    }

    override fun onPause() {
        visible = false
        hints.stop()
        web?.onPause()
        video.watch(false)
        stopFinding()
        super.onPause()
    }

    override fun onDestroy() {
        root.removeCallbacks(again)
        web?.destroy()
        saver.close()
        hints.close()
        worker.shutdownNow()
        super.onDestroy()
    }

    // ---------- 没连上时的画面 ----------
    private fun show(screen: Screen, view: () -> View) {
        shown = screen
        draw = view
        root.removeAllViews()
        dropWeb()
        root.addView(view(), fill())
    }

    private fun wide(v: View, height: Int, top: Int) = v.apply { layoutParams = LinearLayout.LayoutParams(-1, height).apply { topMargin = dp(top) } }

    private fun welcome(note: String = "用手机找助手聊天，它在电脑上干活") = show(Screen.WELCOME) { page("赛博打工人", note, listOf(
        wide(steps(listOf("电脑上打开赛博打工人", "助手窗口右上角 ⋯ › 连手机，会出现二维码", "点下面的按钮，扫一下")), -2, 0),
        wide(button("扫码连接", R.drawable.ic_scan, true, ::startScan), dp(52), 24),
        wide(label("手机和电脑要连同一个 Wi-Fi", 13f, R.color.text3).apply { gravity = Gravity.CENTER }, -2, 14),
    )) }

    private fun offline() {
        val c = computer ?: return welcome()
        if (shown != Screen.OFFLINE) show(Screen.OFFLINE) { page("没找到「${c.name}」", "看看电脑上的赛博打工人开着没有，\n手机和它是不是同一个 Wi-Fi", listOf(
            wide(label("正在接着找，找到了自己连上", 13f, R.color.text3).apply { gravity = Gravity.CENTER }, -2, 0),
            wide(button("换一台电脑", R.drawable.ic_scan, false, ::startScan), dp(52), 16),
        )) }
        find(c)
        root.removeCallbacks(again)
        root.postDelayed(again, RETRY_MS)
    }

    private val again = Runnable { if (shown == Screen.OFFLINE) check() }

    private fun startScan() = scan.launch(Intent(this, ScanActivity::class.java))

    // ---------- 配对 ----------
    private fun pair(invite: Invite) {
        show(Screen.BUSY) { page("正在连电脑…", invite.host, emptyList()) }
        worker.execute {
            val got = runCatching { PinnedHttp.pair(invite, Build.MODEL) }
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                got.onSuccess { c -> use(c); chat("/pair#done=${Uri.encode(c.name)}") }
                got.onFailure { e ->
                    val why = if (e is PinnedHttp.Expired) "这个二维码过期了，在电脑上换一个再扫" else "没连上电脑，看看是不是同一个 Wi-Fi，再扫一次"
                    // 换一台没换成：原来那台还在，接着用
                    if (computer == null) welcome(why) else { android.widget.Toast.makeText(this, why, android.widget.Toast.LENGTH_LONG).show(); chat() }
                }
            }
        }
    }

    private fun use(c: Computer) {
        computer = c
        store.save(c)
        NoticeService.sync(this)
    }

    private fun forget() {
        computer = null
        store.clear()
        NoticeService.sync(this)
        CookieManager.getInstance().removeAllCookies(null)
        stopFinding()
        welcome("电脑上把这台手机移除了，要用就再扫一次")
    }

    // ---------- 连没连着、换了地址没有 ----------
    private fun check() {
        val c = computer ?: return
        if (checking) return
        checking = true
        worker.execute {
            val got = PinnedHttp.reach(c)
            runOnUiThread {
                checking = false
                if (isDestroyed || computer != c) return@runOnUiThread
                when (got) {
                    Reach.OK -> { stopFinding(); if (shown != Screen.CHAT) chat() }
                    Reach.REVOKED -> forget()
                    Reach.OFFLINE -> offline()
                }
            }
        }
    }

    private fun find(c: Computer) {
        if (finder != null) return
        finder = Finder(this, c.fingerprint) { host, port ->
            val now = computer
            if (now != null && (now.host != host || now.port != port)) {
                val moved = now.copy(host = host, port = port)
                worker.execute {
                    if (PinnedHttp.reach(moved) == Reach.OK) runOnUiThread {
                        if (!isDestroyed && computer == now) { use(moved); stopFinding(); chat() }
                    }
                }
            }
        }.also { it.start() }
    }

    private fun stopFinding() {
        finder?.stop()
        finder = null
    }

    // ---------- 助手页 ----------
    @SuppressLint("SetJavaScriptEnabled")
    private fun chat(path: String = "/m") {
        val c = computer ?: return welcome()
        dropWeb()
        val view = WebView(this).apply {
            setBackgroundColor(getColor(R.color.bg))
            overScrollMode = View.OVER_SCROLL_NEVER
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.textZoom = 100
            webViewClient = Client(c)
            webChromeClient = Chrome()
            addJavascriptInterface(Shell(), "CwShell")
        }
        web = view
        with(CookieManager.getInstance()) {
            setAcceptCookie(true)
            setCookie(c.origin, "${PinnedHttp.cookie(c)}; Path=/; Max-Age=34560000; Secure; HttpOnly; SameSite=Lax") {
                if (web === view) view.loadUrl(c.origin + path)
            }
        }
        shown = Screen.CHAT
        draw = null
        root.removeAllViews()
        root.addView(view, fill())
        view.requestFocus()  // 网页没有焦点时，内核会一直压着开麦克风的请求：打开后头一下就按话筒，录不了
    }

    private fun dropWeb() {
        dimmed = false
        repaint()
        val old = web ?: return
        web = null
        hints.pageReady(false)
        (old.parent as? ViewGroup)?.removeView(old)
        old.destroy()
    }

    private fun back() {
        val view = web ?: return finish()
        if (video.showing) return leaveVideo()
        view.evaluateJavascript("!!(window.cwBack && window.cwBack())") { handled -> if (handled != "true") moveTaskToBack(true) }
    }

    /** 退出全屏：网页先把控制条藏起来再叫 leaveFull；网页不管的话直接退。 */
    private fun leaveVideo() {
        val view = web ?: return video.close()
        view.evaluateJavascript("!!(window.cwLeave && window.cwLeave())") { handled -> if (handled != "true") video.close() }
    }

    // ---------- 后台提醒、麦克风 ----------
    private fun setNotices(on: Boolean) {
        val allowed = NotificationManagerCompat.from(this).areNotificationsEnabled()
        notices.on = on && allowed
        NoticeService.sync(this)
        web?.evaluateJavascript("window.cwNotices && cwNotices(${notices.on})", null)
    }

    private fun wantNotices(on: Boolean) {
        val asked = notices.asked
        when {
            !on || NotificationManagerCompat.from(this).areNotificationsEnabled() -> setNotices(on)
            Build.VERSION.SDK_INT >= 33 && (!asked || shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)) -> {
                notices.asked = true
                askNotices.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
            else -> {  // 系统里关掉了，App 再问也不弹：带到设置里去开
                setNotices(false)
                runCatching { startActivity(Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, packageName)) }
            }
        }
    }

    private fun giveMic(ok: Boolean) {
        wantsMic?.let { if (ok) it.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) else it.deny() }
        wantsMic = null
    }

    // ---------- 选文件、拍照、存到手机 ----------
    private fun give(files: List<Uri>) {
        picked?.onReceiveValue(files.toTypedArray())
        picked = null
    }

    private fun takePhoto() {
        val folder = File(cacheDir, "camera").apply { mkdirs() }
        folder.listFiles()?.forEach { if (System.currentTimeMillis() - it.lastModified() > DAY_MS) it.delete() }  // 以前拍了发过的
        val file = File(folder, "${System.currentTimeMillis()}.jpg")
        val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
        shot = uri
        runCatching { camera.launch(uri) }.onFailure { give(emptyList()) }
    }

    private fun saved(id: String, pct: Int, error: String?) {
        web?.evaluateJavascript("window.cwSaved && cwSaved(${JSONObject.quote(id)}, $pct, ${error?.let(JSONObject::quote)})", null)
    }

    /** 网页里能叫的：换一台、电脑的名字、断线了去看看、把视频库里的一个文件存到手机。 */
    private inner class Shell {
        @JavascriptInterface fun rescan() = runOnUiThread { if (web != null) startScan() }
        @JavascriptInterface fun lost() = runOnUiThread { if (shown == Screen.CHAT) check() }
        @JavascriptInterface fun place(x: Float, y: Float, w: Float, h: Float, aspect: Float) = runOnUiThread { video.place(x, y, w, h, aspect) }
        @JavascriptInterface fun drawn(fullscreen: Boolean, wide: Boolean) = runOnUiThread { video.drawn(fullscreen, wide) }
        @JavascriptInterface fun leaveFull() = runOnUiThread { video.close() }
        @JavascriptInterface fun tilt(on: Boolean) = runOnUiThread { video.watch(on) }
        @JavascriptInterface fun turn(on: Boolean) = runOnUiThread { live(on) }
        @JavascriptInterface fun look(): String = Look.of(this@MainActivity)
        @JavascriptInterface fun dark(): Boolean = this@MainActivity.dark
        @JavascriptInterface fun setLook(look: String) = runOnUiThread { Look.keep(this@MainActivity, look); wearLook(); repaint() }
        @JavascriptInterface fun dim(on: Boolean) = runOnUiThread { dimmed = on; repaint() }
        @JavascriptInterface fun save(id: String, path: String, name: String) {
            val c = this@MainActivity.computer ?: return
            if (savesFrom(path)) saver.save(c, id, path, name)
        }
        /** 这个地址的文件存不存得了：网页先问，存不了的不让点。 */
        @JavascriptInterface fun savesFrom(path: String): Boolean = SAVED_UNDER.any(path::startsWith)
        /** 网页看这一版认不认图片：老版没有这个方法。 */
        @JavascriptInterface fun savesPictures(): Boolean = true
        /** files：[[文件名, 字节数], …]，回同样长的 [true / false]。 */
        @JavascriptInterface fun saved(files: String): String {
            val asked = JSONArray(files)
            return JSONArray(saver.kept(List(asked.length()) { i -> asked.getJSONArray(i).let { it.getString(0) to it.getLong(1) } })).toString()
        }
        @JavascriptInterface fun openSaved(name: String, bytes: Long): Boolean = saver.open(this@MainActivity, name, bytes)
        @JavascriptInterface fun stopSaving(id: String) = saver.stop(id)
        @JavascriptInterface fun volume(): Float = levels.volume()
        @JavascriptInterface fun setVolume(x: Float) = levels.setVolume(x)
        @JavascriptInterface fun brightness(): Float = levels.brightness()
        @JavascriptInterface fun setBrightness(x: Float) = runOnUiThread { levels.setBrightness(x) }
        @JavascriptInterface fun ready() = runOnUiThread { hints.pageReady(true) }
        @JavascriptInterface fun askPhotos() = runOnUiThread {
            if (!hints.allowed && !hints.asked) { hints.asked = true; this@MainActivity.askPhotos.launch(hints.permission) }
        }
        @JavascriptInterface fun notices(): Boolean = this@MainActivity.notices.on && NotificationManagerCompat.from(this@MainActivity).areNotificationsEnabled()
        @JavascriptInterface fun setNotices(on: Boolean) = runOnUiThread { wantNotices(on) }
        /** 第一次派活时问一次；以后在设置里开关。 */
        @JavascriptInterface fun askNotices() = runOnUiThread {
            if (!this@MainActivity.notices.asked) { wantNotices(true); this@MainActivity.notices.asked = true }
        }
        @JavascriptInterface fun buzz() = runOnUiThread { web?.performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS) }
        /** 按住说话、可以开口了：和搜狗输入法长按空格同一种震动（震 30 毫秒、停 10、再震 30，默认强度）。 */
        @JavascriptInterface fun buzzTalk() = runOnUiThread {
            getSystemService(android.os.Vibrator::class.java)?.vibrate(android.os.VibrationEffect.createWaveform(longArrayOf(0, 30, 10, 30), -1))
        }
        @JavascriptInterface fun computer(): String = this@MainActivity.computer?.name.orEmpty()
    }

    private inner class Client(private val c: Computer) : WebViewClient() {
        private fun ours(uri: Uri) = uri.scheme == "https" && uri.host == c.host && uri.port == c.port

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (ours(request.url)) return false
            if (request.url.scheme in listOf("http", "https")) runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
            return true  // 别的网址用系统浏览器开，壳子里只有自己的页面
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            if (request.isForMainFrame && request.url.path == "/pair" && request.isRedirect) view.post { if (web === view) forget() }
            return request.url.path?.takeIf { ours(request.url) && it.startsWith(Hints.PATH) }?.let(hints::image)
        }

        // 证书是自签的：指纹和扫码时拿到的一样才放行
        @SuppressLint("WebViewClientOnReceivedSslError")
        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            val same = ours(Uri.parse(error.url)) && certOf(error)?.let(::fingerprintOf) == c.fingerprint
            if (same) handler.proceed() else handler.cancel()
        }

        private fun certOf(error: SslError): ByteArray? =
            if (Build.VERSION.SDK_INT >= 29) error.certificate.x509Certificate?.encoded
            else android.net.http.SslCertificate.saveState(error.certificate)?.getByteArray("x509-certificate")

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame && web === view) offline()
        }
    }

    // ---------- 视频全屏 ----------

    private inner class Chrome : WebChromeClient() {
        /** 只给自己的页面，只给麦克风。 */
        override fun onPermissionRequest(request: PermissionRequest) {
            val ours = computer?.let { request.origin.toString().trimEnd('/') == it.origin } == true
            if (!ours || request.resources.toList() != listOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) return request.deny()
            giveMic(false)
            wantsMic = request
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) giveMic(true)
            else askMic.launch(Manifest.permission.RECORD_AUDIO)
        }
        override fun onPermissionRequestCanceled(request: PermissionRequest) { if (wantsMic === request) wantsMic = null }
        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            give(emptyList())  // 上一次没选完的：告诉网页没选
            picked = callback
            val type = params.acceptTypes.firstOrNull { it.isNotBlank() }
            when {
                !params.isCaptureEnabled && type?.startsWith("image/") == true ->
                    album.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                !params.isCaptureEnabled -> runCatching { pick.launch("*/*") }.onFailure { give(emptyList()) }
                checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED -> takePhoto()
                else -> askCamera.launch(Manifest.permission.CAMERA)
            }
            return true
        }
        override fun onShowCustomView(view: View, callback: CustomViewCallback) = video.open(view) { callback.onCustomViewHidden() }
        override fun onHideCustomView() = video.remove()
    }

    /** 横着看直播：横过来、收起状态栏和导航栏、屏幕不自己熄；退出都还原。 */
    private fun live(on: Boolean) {
        turning = on
        if (video.showing) return
        video.bars(!on)
        if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        rest()
    }

    /** 平时的方向：点了旋转看直播时横着（左横右横都行，锁了自动旋转也横过来）；手机上别的都竖着，平板随便转。 */
    private fun rest() {
        val phone = resources.configuration.smallestScreenWidthDp < 600
        requestedOrientation = when {
            turning -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            phone -> ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
            else -> ActivityInfo.SCREEN_ORIENTATION_FULL_USER
        }
    }

    companion object {
        private const val RETRY_MS = 4000L
        private const val DAY_MS = 86_400_000L
        /** 正看着 App：后台提醒不用再弹。 */
        @Volatile var visible = false
            private set
    }
}

/** 「存到手机」能下的地址：视频、剪好的视频、聊天里的图、视频分镜、表情包。 */
private val SAVED_UNDER = listOf("/api/videos/file/", "/api/edits/file/", "/api/images/file/", "/api/videos/brief/", "/api/stickers/made/")
