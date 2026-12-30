package com.cyberworker.phone

/** 这台手机现在是不是正投在电脑上：电脑隔几秒把手机的时间写进系统属性，太久没写就不算。 */
object Mirror {
    private const val PROPERTY = "debug.cw.mirrored"
    private const val FRESH_S = 30L

    fun on(): Boolean = runCatching {
        val told = ProcessBuilder("getprop", PROPERTY).start().inputStream.bufferedReader().use { it.readText() }.trim().toLong()
        System.currentTimeMillis() / 1000 - told in -FRESH_S..FRESH_S
    }.getOrDefault(false)
}
