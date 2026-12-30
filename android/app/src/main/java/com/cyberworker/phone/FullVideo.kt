package com.cyberworker.phone

import android.app.Activity
import android.content.pm.ActivityInfo
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.OrientationEventListener
import android.view.PixelCopy
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.animation.PathInterpolator
import android.webkit.WebView
import android.widget.FrameLayout
import android.widget.ImageView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import kotlin.math.min

/**
 * 全屏看视频：屏幕方向不变，画面从它原来的位置绕自己的中心转过去、同时放大到铺满；退出时原路转回来。
 * 正投在电脑上时不这样转，改成真的转屏：电脑上的手机外壳跟着屏幕方向，整台一起转过去。
 * 转的是当前这一帧的截图：网页进出全屏要重新排版，直接转网页会卡得只剩头尾两帧。排好了再换成真画面。
 */
class FullVideo(private val activity: Activity, private val web: () -> WebView?, private val onClosed: () -> Unit) {
    private enum class State { NONE, OPENING, FULL, CLOSING }

    private val decor get() = activity.window.decorView as ViewGroup
    private val main = Handler(Looper.getMainLooper())
    private var state = State.NONE
    private var view: View? = null  // 网页给的全屏画面
    private var still: ImageView? = null  // 正在转的那一帧
    private var page: ImageView? = null  // 进全屏前整页的样子，垫在底下慢慢变黑
    private var shade: View? = null
    private var left: (() -> Unit)? = null
    private var waiting: (() -> Unit)? = null  // 等网页按新大小画好

    private var inline = RectF()  // 画面原来在哪（窗口里的像素）
    private var ratio = 16f / 9f
    private var shot: Bitmap? = null  // 点全屏那一刻的整个窗口
    private var copying = false  // 截图还没拿到
    private var begin: (() -> Unit)? = null  // 等截图拿到再开始转
    private var turn = false
    private var turnedScreen = false  // 投屏时：屏幕真的转了，不是只转画面
    private var turned = 90f  // 手机往哪边横：画面顺时针转 90 度，或者反过来

    private val tilt = object : OrientationEventListener(activity) {
        override fun onOrientationChanged(degrees: Int) {
            val want = when (degrees) { in 240..300 -> 90f; in 60..120 -> -90f; else -> return }
            if (want == turned) return
            if (state == State.OPENING || state == State.CLOSING) return
            turned = want
            if (state == State.FULL && turn) view?.animate()?.rotation(want)?.setDuration(TURN_MS)?.setInterpolator(EASE)?.start()
        }
    }

    val showing get() = state != State.NONE

    fun watch(on: Boolean) = if (on && tilt.canDetectOrientation()) tilt.enable() else tilt.disable()

    /** 网页要进全屏了：画面现在在哪（都是占网页宽的比例）、宽高比。趁还没变样先截下来。 */
    fun place(x: Float, y: Float, w: Float, h: Float, aspect: Float) {
        val from = web() ?: return
        if (showing) return
        if (aspect > 0) ratio = aspect
        val at = IntArray(2).also(from::getLocationInWindow)
        val k = from.width.toFloat()
        inline = fit(RectF(at[0] + x * k, at[1] + y * k, at[0] + (x + w) * k, at[1] + (y + h) * k), ratio)
        shot = null
        copying = true
        copy {
            copying = false
            shot = it
            begin?.invoke()
        }
    }

    fun open(v: View, onLeft: () -> Unit) {
        remove()
        state = State.OPENING
        view = v
        left = onLeft
        turn = ratio >= 1f && decor.height > decor.width  // 横的视频、竖着拿的手机才转
        if (turn && Mirror.on()) return turnScreen(v)
        activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LOCKED
        activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        // 截图比网页要全屏晚到一两帧：等到了再转
        val once = { begin = null; main.removeCallbacksAndMessages(null); if (state == State.OPENING) spin() }
        if (!copying) return once()
        begin = once
        main.postDelayed({ if (begin === once) once() }, SHOT_MS)
    }

    /** 真的转屏：画面直接铺满，转的动作交给电脑上的外壳。退出时 onClosed 把屏幕方向改回来。 */
    private fun turnScreen(v: View) {
        turn = false
        turnedScreen = true
        begin = null
        shot = null
        activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        bars(false)
        shade = View(activity).apply { setBackgroundColor(Color.BLACK); isClickable = true }.also { decor.addView(it, FrameLayout.LayoutParams(-1, -1)) }
        decor.addView(v, FrameLayout.LayoutParams(-1, -1, Gravity.CENTER))
        activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        state = State.FULL
    }

    /** 截下来的那一帧从原处转到铺满。 */
    private fun spin() {
        bars(false)
        val whole = shot
        shot = null
        if (whole != null) page = picture(whole, RectF(0f, 0f, decor.width.toFloat(), decor.height.toFloat()))
        shade = View(activity).apply { setBackgroundColor(Color.BLACK); alpha = 0f; isClickable = true }.also { decor.addView(it, FrameLayout.LayoutParams(-1, -1)) }
        val frame = whole?.let { crop(it, inline) }
        if (frame == null) return attach()
        still = picture(frame, inline)
        move(still!!, inline, if (turn) turned else 0f, full(), 1f, ::attach)
    }

    /** 转完了：真画面先放在黑底下面（网页还没排好，别漏出来），画好了再撤掉黑底和那一帧。 */
    private fun attach() {
        val v = view ?: return
        val w = decor.width
        val h = decor.height
        shade?.alpha = 1f
        drop(page)
        page = null
        v.rotation = if (turn) turned else 0f
        decor.addView(v, shade?.let(decor::indexOfChild) ?: -1, FrameLayout.LayoutParams(if (turn) h else w, if (turn) w else h, Gravity.CENTER))
        whenDrawn {
            state = State.FULL
            shade?.visibility = View.INVISIBLE
            fade()
        }
    }

    /** 转回原来的位置再收起。 */
    fun close() {
        if (state != State.FULL || turnedScreen) return remove()
        state = State.CLOSING
        copy { whole ->
            if (state != State.CLOSING) return@copy
            val box = full()
            val frame = whole?.let { crop(it, if (turn) swap(box) else box) } ?: return@copy remove()
            drop(still)
            val now = if (turn) swap(box) else box
            still = picture(frame, now)
            shade?.visibility = View.VISIBLE
            drop(view)
            view = null
            whenDrawn {
                bars(true)
                val s = still ?: return@whenDrawn
                // 截下来的这一帧已经是横着的：转回去就是反着转 90 度
                val end = if (turn) RectF(0f, 0f, inline.height(), inline.width()).apply { offset(inline.centerX() - width() / 2, inline.centerY() - height() / 2) } else inline
                move(s, now, if (turn) -turned else 0f, end, 0f) { finish(); fade() }
            }
            leave()  // 网页在底下排回原样，排好了才开始转
        }
    }

    /** 网页按新大小画好了（[wide] = 现在是横着的大小）。 */
    fun drawn(fullscreen: Boolean, wide: Boolean) {
        val ok = if (state == State.OPENING) fullscreen && wide == (turn || decor.width > decor.height) else state == State.CLOSING && !fullscreen
        if (!ok) return
        val go = waiting ?: return
        web()?.postVisualStateCallback(1, object : WebView.VisualStateCallback() {
            override fun onComplete(id: Long) { decor.postOnAnimation { if (waiting === go) go() } }
        })
    }

    /** 马上收起，不做动画（网页自己退出了全屏、页面关了）。 */
    fun remove() {
        if (state == State.NONE || (state == State.CLOSING && view == null)) return  // 正在转回去：转完自己收
        still?.animate()?.cancel()
        drop(view)
        view = null
        drop(still)
        still = null
        bars(true)
        leave()
        finish()
    }

    private fun finish() {
        state = State.NONE
        turnedScreen = false
        waiting = null
        begin = null
        main.removeCallbacksAndMessages(null)
        drop(page)
        page = null
        drop(shade)
        shade = null
        activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        onClosed()
    }

    private fun leave() {
        val told = left
        left = null
        told?.invoke()
    }

    private fun whenDrawn(then: () -> Unit) {
        val once = { waiting = null; main.removeCallbacksAndMessages(null); then() }
        waiting = once
        main.postDelayed({ if (waiting === once) once() }, WAIT_MS)
    }

    /** 从 [a] 走到 [b]：中心沿直线走，绕自己的中心转，同时放大缩小；底下同时变黑或变亮。 */
    private fun move(v: View, a: RectF, turnBy: Float, b: RectF, dark: Float, end: () -> Unit) {
        val scale = if (b.width() > 0) b.width() / a.width() else 1f
        shade?.animate()?.alpha(dark)?.setDuration(TURN_MS)?.start()
        v.animate().rotation(turnBy).scaleX(scale).scaleY(scale)
            .translationXBy(b.centerX() - a.centerX()).translationYBy(b.centerY() - a.centerY())
            .setDuration(TURN_MS).setInterpolator(EASE).withEndAction(end).start()
    }

    /** 那一帧淡掉，露出底下的真画面。 */
    private fun fade() {
        val s = still ?: return
        still = null
        s.animate().alpha(0f).setDuration(FADE_MS).withEndAction { drop(s) }.start()
    }

    private fun picture(b: Bitmap, at: RectF) = ImageView(activity).apply {
        setImageBitmap(b)
        scaleType = ImageView.ScaleType.FIT_XY
        translationX = at.left
        translationY = at.top
        decor.addView(this, FrameLayout.LayoutParams(at.width().toInt(), at.height().toInt(), Gravity.TOP or Gravity.LEFT))
    }

    /** 铺满时画面的大小和位置（没转之前的宽高）。 */
    private fun full(): RectF {
        val w = decor.width.toFloat()
        val h = decor.height.toFloat()
        val box = if (turn) RectF((w - h) / 2, (h - w) / 2, (w + h) / 2, (h + w) / 2) else RectF(0f, 0f, w, h)
        return fit(box, ratio)
    }

    private fun swap(r: RectF) = RectF(r.centerX() - r.height() / 2, r.centerY() - r.width() / 2, r.centerX() + r.height() / 2, r.centerY() + r.width() / 2)

    private fun fit(box: RectF, ratio: Float): RectF {
        val w = min(box.width(), box.height() * ratio)
        val h = w / ratio
        return RectF(box.centerX() - w / 2, box.centerY() - h / 2, box.centerX() + w / 2, box.centerY() + h / 2)
    }

    private fun crop(b: Bitmap, r: RectF): Bitmap? {
        val at = Rect().also(r::round)
        if (!at.intersect(0, 0, b.width, b.height) || at.isEmpty) return null
        return Bitmap.createBitmap(b, at.left, at.top, at.width(), at.height())
    }

    private fun copy(then: (Bitmap?) -> Unit) {
        val b = Bitmap.createBitmap(decor.width, decor.height, Bitmap.Config.ARGB_8888)
        try {
            PixelCopy.request(activity.window, b, { then(if (it == PixelCopy.SUCCESS) b else null) }, Handler(Looper.getMainLooper()))
        } catch (_: IllegalArgumentException) {  // 窗口还没画出来
            then(null)
        }
    }

    private fun drop(v: View?) { v?.let(decor::removeView) }

    fun bars(show: Boolean) {
        if (Build.VERSION.SDK_INT >= 28) activity.window.attributes = activity.window.attributes.apply {
            layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        val c = WindowCompat.getInsetsController(activity.window, decor)
        if (show) c.show(WindowInsetsCompat.Type.systemBars()) else c.hide(WindowInsetsCompat.Type.systemBars())
    }

    private companion object {
        const val TURN_MS = 320L
        const val FADE_MS = 120L
        const val WAIT_MS = 700L
        const val SHOT_MS = 200L
        val EASE = PathInterpolator(.3f, 0f, .1f, 1f)
    }
}
