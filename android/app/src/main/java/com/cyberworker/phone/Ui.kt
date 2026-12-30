package com.cyberworker.phone

import android.app.Activity
import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewOutlineProvider
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.annotation.ColorRes
import androidx.annotation.DrawableRes
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat

/** 没连上电脑时的几个画面（连上以后都是电脑上的网页）：颜色、圆角照定稿。 */
fun Context.dp(v: Int) = (v * resources.displayMetrics.density + .5f).toInt()

fun Context.shape(@ColorRes fill: Int, radius: Int, @ColorRes line: Int? = null) = GradientDrawable().apply {
    setColor(getColor(fill))
    cornerRadius = dp(radius).toFloat()
    if (line != null) setStroke(dp(1), getColor(line))
}

fun Context.label(words: String, size: Float, @ColorRes color: Int, bold: Boolean = false) = TextView(this).apply {
    text = words
    textSize = size
    setTextColor(getColor(color))
    if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
    setLineSpacing(0f, 1.2f)
}

fun Context.button(words: String, @DrawableRes icon: Int?, primary: Boolean, act: () -> Unit) = LinearLayout(this).apply {
    gravity = Gravity.CENTER
    background = if (primary) shape(R.color.accent, 14) else shape(R.color.card, 14, R.color.line)
    val color = if (primary) R.color.on_accent else R.color.text
    if (icon != null) addView(ImageView(context).apply { setImageResource(icon); setColorFilter(getColor(color)) },
        LinearLayout.LayoutParams(dp(20), dp(20)).apply { marginEnd = dp(8) })
    addView(label(words, 16f, color, bold = true))
    isClickable = true
    isFocusable = true
    contentDescription = words
    setOnClickListener { act() }
}

/** 内容避开状态栏、导航条和键盘。 */
fun Activity.fitInsets(root: View, keyboard: Boolean = true, hold: () -> Boolean = { false }) {
    WindowCompat.setDecorFitsSystemWindows(window, false)
    ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
        if (hold()) return@setOnApplyWindowInsetsListener WindowInsetsCompat.CONSUMED
        val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
        val ime = if (keyboard) insets.getInsets(WindowInsetsCompat.Type.ime()).bottom else 0
        v.setPadding(bars.left, bars.top, bars.right, maxOf(bars.bottom, ime))
        WindowInsetsCompat.CONSUMED
    }
}

/** 图标 + 标题 + 一行小字在上半屏居中，[below] 贴着底。第一次打开、连不上都用它。 */
fun Context.page(title: String, note: String, below: List<View>): View = LinearLayout(this).apply {
    orientation = LinearLayout.VERTICAL
    setPadding(dp(24), dp(24), dp(24), dp(20))
    setBackgroundColor(getColor(R.color.bg))
    val top = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        addView(ImageView(context).apply {
            setImageResource(R.drawable.logo)
            background = shape(R.color.card, 24)
            outlineProvider = ViewOutlineProvider.BACKGROUND
            clipToOutline = true
        }, LinearLayout.LayoutParams(dp(96), dp(96)))
        addView(label(title, 25f, R.color.text, bold = true).apply { gravity = Gravity.CENTER },
            LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(18) })
        addView(label(note, 15f, R.color.text2).apply { gravity = Gravity.CENTER },
            LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(8) })
    }
    addView(top, LinearLayout.LayoutParams(-1, 0, 1f))
    below.forEach { addView(it) }
}

fun Context.steps(lines: List<String>): View = LinearLayout(this).apply {
    orientation = LinearLayout.VERTICAL
    background = shape(R.color.card, 18, R.color.line)
    setPadding(dp(18), dp(11), dp(18), dp(11))
    lines.forEachIndexed { i, words ->
        addView(LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(7), 0, dp(7))
            addView(label("${i + 1}", 12f, R.color.text, bold = true).apply {
                gravity = Gravity.CENTER
                background = shape(R.color.card2, 12)
            }, LinearLayout.LayoutParams(dp(24), dp(24)).apply { marginEnd = dp(12) })
            addView(label(words, 15f, R.color.text), LinearLayout.LayoutParams(0, -2, 1f))
        })
    }
}

fun fill() = FrameLayout.LayoutParams(-1, -1)
