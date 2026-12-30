package com.cyberworker.phone

import android.app.Activity
import android.app.UiModeManager
import android.content.Context
import android.content.res.Configuration
import android.content.res.Configuration.UI_MODE_NIGHT_MASK
import android.content.res.Configuration.UI_MODE_NIGHT_NO
import android.content.res.Configuration.UI_MODE_NIGHT_YES
import android.content.res.Resources
import android.os.Build
import androidx.core.view.WindowCompat

/** 外观：dark / light / system，和电脑是同一个设置，由网页同步；这里记着上次的，开 App 的第一眼和没连上电脑时用。颜色在 values（深）和 values-notnight（浅）。 */
object Look {
    private val ALL = listOf("dark", "light", "system")
    private fun prefs(c: Context) = c.getSharedPreferences("look", Context.MODE_PRIVATE)

    fun of(c: Context): String = prefs(c).getString("look", null) ?: "dark"
    fun keep(c: Context, look: String) { if (look in ALL) prefs(c).edit().putString("look", look).apply() }
}

val Context.dark get() = resources.configuration.uiMode and UI_MODE_NIGHT_MASK != UI_MODE_NIGHT_NO

/** 一直用深色的地方（取景框盖在相机画面上）。 */
fun Context.alwaysDark(): Context = createConfigurationContext(Configuration(resources.configuration).apply { night(UI_MODE_NIGHT_YES) })

private fun Configuration.night(mode: Int) { uiMode = uiMode and UI_MODE_NIGHT_MASK.inv() or mode }

/** 按选的换上颜色。Android 12 起也告诉系统，开 App 那一下的底色才对。 */
fun Activity.wearLook() {
    val look = Look.of(this)
    val modern = Build.VERSION.SDK_INT >= 31
    if (modern) getSystemService(UiModeManager::class.java).setApplicationNightMode(when (look) {
        "dark" -> UiModeManager.MODE_NIGHT_YES
        "light" -> UiModeManager.MODE_NIGHT_NO
        else -> UiModeManager.MODE_NIGHT_AUTO  // 这里的意思是跟系统走；换好了系统会来叫 onConfigurationChanged
    })
    val mode = when (look) {
        "dark" -> UI_MODE_NIGHT_YES
        "light" -> UI_MODE_NIGHT_NO
        else -> if (modern) return dress() else Resources.getSystem().configuration.uiMode and UI_MODE_NIGHT_MASK
    }
    if (resources.configuration.uiMode and UI_MODE_NIGHT_MASK != mode) {
        @Suppress("DEPRECATION")
        resources.updateConfiguration(Configuration(resources.configuration).apply { night(mode) }, resources.displayMetrics)
    }
    dress()
}

private fun Activity.dress() {
    theme.applyStyle(R.style.App, true)
    barIcons(light = dark)
}

/** 状态栏和导航栏上的图标用白的还是黑的。 */
fun Activity.barIcons(light: Boolean) {
    if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = false
    with(WindowCompat.getInsetsController(window, window.decorView)) {
        isAppearanceLightStatusBars = !light
        isAppearanceLightNavigationBars = !light
    }
}
