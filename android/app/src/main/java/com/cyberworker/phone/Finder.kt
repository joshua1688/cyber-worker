package com.cyberworker.phone

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Handler
import android.os.Looper

/**
 * 电脑换了地址（路由器重新分配）时，在同一个 Wi-Fi 上按 mDNS / DNS-SD 找回来。
 * 广播谁都能发，所以这里只按指纹挑，连上去时证书还要再对一遍（PinnedHttp）。
 */
class Finder(context: Context, private val fingerprint: String, private val found: (String, Int) -> Unit) {
    private val nsd = context.getSystemService(NsdManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private val waiting = ArrayDeque<NsdServiceInfo>()
    private var resolving = false
    private var running = false

    private val discovery = object : NsdManager.DiscoveryListener {
        override fun onServiceFound(info: NsdServiceInfo) { main.post { waiting += info; next() } }
        override fun onServiceLost(info: NsdServiceInfo) = Unit
        override fun onDiscoveryStarted(type: String) = Unit
        override fun onDiscoveryStopped(type: String) = Unit
        override fun onStartDiscoveryFailed(type: String, code: Int) { main.post { running = false } }
        override fun onStopDiscoveryFailed(type: String, code: Int) = Unit
    }

    fun start() {
        if (running || nsd == null) return
        running = true
        runCatching { nsd.discoverServices(TYPE, NsdManager.PROTOCOL_DNS_SD, discovery) }.onFailure { running = false }
    }

    fun stop() {
        if (!running) return
        running = false
        waiting.clear()
        runCatching { nsd.stopServiceDiscovery(discovery) }
    }

    @Suppress("DEPRECATION")  // 新的回调要 API 34
    private fun next() {  // 系统一次只能解析一个
        if (resolving || !running) return
        val info = waiting.removeFirstOrNull() ?: return
        resolving = true
        nsd.resolveService(info, object : NsdManager.ResolveListener {
            override fun onResolveFailed(info: NsdServiceInfo, code: Int) { main.post { resolving = false; next() } }
            override fun onServiceResolved(info: NsdServiceInfo) {
                val print = info.attributes["f"]?.toString(Charsets.US_ASCII)
                val host = info.host?.hostAddress
                main.post {
                    resolving = false
                    if (running && print == fingerprint && host != null && Invite.isLan(host)) found(host, info.port)
                    next()
                }
            }
        })
    }

    private companion object { const val TYPE = "_cyberworker._tcp." }
}
