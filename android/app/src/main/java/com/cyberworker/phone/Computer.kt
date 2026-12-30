package com.cyberworker.phone

import android.content.Context

/** 配过对的那台电脑。token 是这台手机的钥匙，只存在 App 自己的目录里（不进备份）。 */
data class Computer(val name: String, val host: String, val port: Int, val fingerprint: String, val token: String) {
    val origin get() = "https://$host:$port"
}

class ComputerStore(context: Context) {
    private val prefs = context.getSharedPreferences("computer", Context.MODE_PRIVATE)

    fun load(): Computer? {
        val host = prefs.getString("host", null) ?: return null
        return Computer(prefs.getString("name", "")!!, host, prefs.getInt("port", 0),
            prefs.getString("fingerprint", "")!!, prefs.getString("token", "")!!)
    }

    fun save(c: Computer) = prefs.edit().putString("name", c.name).putString("host", c.host).putInt("port", c.port)
        .putString("fingerprint", c.fingerprint).putString("token", c.token).apply()

    fun clear() = prefs.edit().clear().apply()
}
