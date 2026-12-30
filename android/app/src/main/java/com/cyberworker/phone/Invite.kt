package com.cyberworker.phone

import java.net.Inet4Address
import java.net.InetAddress
import java.net.URI

/** 电脑上那个二维码的内容：地址、一次性口令、证书指纹（SHA-256 的前 128 位，base64url）。 */
data class Invite(val host: String, val port: Int, val code: String, val fingerprint: String) {
    companion object {
        /** 不是我们的二维码、地址不在局域网里：回 null。 */
        fun parse(text: String): Invite? {
            val uri = runCatching { URI(text.trim()) }.getOrNull() ?: return null
            if (uri.scheme != "https" || uri.path != "/pair" || uri.port !in 1..65535 || uri.userInfo != null) return null
            val host = uri.host?.takeIf(::isLan) ?: return null
            val parts = (uri.rawFragment ?: return null).split('&').associate { it.substringBefore('=') to it.substringAfter('=', "") }
            val code = parts["c"].orEmpty()
            val print = parts["f"].orEmpty()
            if (!TOKEN.matches(code) || !PRINT.matches(print)) return null
            return Invite(host, uri.port, code, print)
        }

        private val TOKEN = Regex("[A-Za-z0-9_-]{8,128}")
        private val PRINT = Regex("[A-Za-z0-9_-]{22}")
        private val IPV4 = Regex("\\d{1,3}(\\.\\d{1,3}){3}")

        /** 只认局域网的 IPv4 地址（不认域名：解析结果会变）。 */
        fun isLan(host: String): Boolean {
            if (!IPV4.matches(host) || host.split('.').any { it.toInt() > 255 }) return false
            val ip = InetAddress.getByName(host) as? Inet4Address ?: return false
            return ip.isSiteLocalAddress || ip.isLinkLocalAddress
        }
    }
}
