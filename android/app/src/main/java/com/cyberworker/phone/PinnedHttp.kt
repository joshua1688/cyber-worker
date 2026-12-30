package com.cyberworker.phone

import android.annotation.SuppressLint
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Base64
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager
import org.json.JSONObject

/** 证书指纹：SHA-256 的前 128 位，和二维码里的写法一样。 */
fun fingerprintOf(der: ByteArray): String =
    Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(der).copyOf(16))

/** 证书固定（certificate pinning）：电脑用的是自签证书，只认扫码时拿到的那一张。 */
@SuppressLint("CustomX509TrustManager")
private class PinnedTrust(private val fingerprint: String) : X509TrustManager {
    override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = throw CertificateException()
    override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
        if (fingerprintOf(chain[0].encoded) != fingerprint) throw CertificateException("certificate does not match the paired computer")
    }
    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}

enum class Reach { OK, REVOKED, OFFLINE }

object PinnedHttp {
    private const val TIMEOUT = 5000
    private const val COOKIE = "cw_phone"

    @SuppressLint("BadHostnameVerifier")
    private fun open(origin: String, path: String, fingerprint: String): HttpsURLConnection {
        val tls = SSLContext.getInstance("TLS").apply { init(null, arrayOf(PinnedTrust(fingerprint)), null) }
        return (URL(origin + path).openConnection() as HttpsURLConnection).apply {
            sslSocketFactory = tls.socketFactory
            setHostnameVerifier { _, _ -> true }  // 认的是证书本身，地址会跟着路由器变
            connectTimeout = TIMEOUT
            readTimeout = TIMEOUT
            instanceFollowRedirects = false
            useCaches = false
        }
    }

    class Expired : IOException()

    /** 拿一次性口令换这台手机的钥匙。口令过期抛 [Expired]，连不上抛别的 IOException。 */
    fun pair(invite: Invite, phone: String): Computer {
        val origin = "https://${invite.host}:${invite.port}"
        val http = open(origin, "/pair", invite.fingerprint)
        try {
            http.requestMethod = "POST"
            http.doOutput = true
            http.setRequestProperty("Content-Type", "application/json")
            http.outputStream.use { it.write(JSONObject().put("code", invite.code).put("name", phone).toString().toByteArray()) }
            if (http.responseCode == HttpURLConnection.HTTP_GONE) throw Expired()
            if (http.responseCode != 200) throw IOException("HTTP ${http.responseCode}")
            val name = JSONObject(http.inputStream.bufferedReader().readText()).optString("computer").ifEmpty { "电脑" }
            val token = http.headerFields.entries.filter { it.key.equals("Set-Cookie", true) }.flatMap { it.value }
                .firstOrNull { it.startsWith("$COOKIE=") }?.substringAfter('=')?.substringBefore(';') ?: throw IOException("no key")
            return Computer(name, invite.host, invite.port, invite.fingerprint, token)
        } finally {
            http.disconnect()
        }
    }

    /** 拿电脑上的一个文件（带着这台手机的钥匙）；调用方自己关。 */
    fun get(c: Computer, path: String): HttpURLConnection =
        open(c.origin, path, c.fingerprint).apply { setRequestProperty("Cookie", cookie(c)); readTimeout = 30_000 }

    /** 发一段 JSON，回状态码。 */
    fun post(c: Computer, path: String, body: JSONObject): Int {
        val http = open(c.origin, path, c.fingerprint)
        try {
            http.requestMethod = "POST"
            http.doOutput = true
            http.setRequestProperty("Cookie", cookie(c))
            http.setRequestProperty("Content-Type", "application/json")
            http.outputStream.use { it.write(body.toString().toByteArray()) }
            return http.responseCode
        } finally {
            http.disconnect()
        }
    }

    /** 这个地址上是不是那台电脑、钥匙还管不管用。 */
    fun reach(c: Computer): Reach = try {
        val http = open(c.origin, "/api/build", c.fingerprint)
        http.setRequestProperty("Cookie", cookie(c))
        try {
            when (http.responseCode) {
                200 -> Reach.OK
                401 -> Reach.REVOKED
                else -> Reach.OFFLINE
            }
        } finally {
            http.disconnect()
        }
    } catch (_: IOException) {
        Reach.OFFLINE
    }

    fun cookie(c: Computer) = "$COOKIE=${c.token}"
}
