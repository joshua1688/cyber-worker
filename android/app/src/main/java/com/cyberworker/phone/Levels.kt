package com.cyberworker.phone

import android.app.Activity
import android.media.AudioManager
import android.provider.Settings
import android.view.WindowManager
import kotlin.math.roundToInt

/** 播放器手势调的两样：系统媒体音量、这个窗口的亮度。都是 0–1。 */
class Levels(private val activity: Activity) {
    private val audio = activity.getSystemService(AudioManager::class.java)
    @Volatile private var light = SYSTEM

    fun volume(): Float = audio.getStreamVolume(AudioManager.STREAM_MUSIC).toFloat() / audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)

    /** 静音模式、勿扰时有的手机不让改：不改就是了。 */
    fun setVolume(x: Float) {
        val to = (x.coerceIn(0f, 1f) * audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)).roundToInt()
        runCatching { audio.setStreamVolume(AudioManager.STREAM_MUSIC, to, 0) }
    }

    fun brightness(): Float = light.takeIf { it >= 0 }
        ?: (Settings.System.getInt(activity.contentResolver, Settings.System.SCREEN_BRIGHTNESS, 128) / 255f).coerceIn(0f, 1f)

    /** 只改自己的窗口，离开播放页时传负数还给系统。最暗留 1%，免得整个黑掉看不见。 */
    fun setBrightness(x: Float) {
        light = if (x < 0) SYSTEM else x.coerceIn(0.01f, 1f)
        activity.window.attributes = activity.window.attributes.apply { screenBrightness = light }
    }

    private companion object { const val SYSTEM = WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE }
}
