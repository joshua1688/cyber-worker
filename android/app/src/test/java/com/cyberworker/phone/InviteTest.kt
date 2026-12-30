package com.cyberworker.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class InviteTest {
    private val good = "https://192.168.1.20:9443/pair#c=abcDEF_-12345678&f=leBPgT1FuzIbM-gCiryIPw"

    @Test fun readsOurCode() =
        assertEquals(Invite("192.168.1.20", 9443, "abcDEF_-12345678", "leBPgT1FuzIbM-gCiryIPw"), Invite.parse(good))

    @Test fun refusesEverythingElse() = listOf(
        "hello", good.replace("https", "http"), good.replace("192.168.1.20", "8.8.8.8"), good.replace("192.168.1.20", "pc.example.com"),
        good.replace("192.168.1.20", "192.168.1.999"), good.replace("/pair", "/m"), good.substringBefore('#'),
        good.substringBefore("&f"), good.replace("leBP", "le'P"), good.replace("https://", "https://a@"),
    ).forEach { assertNull(it, Invite.parse(it)) }

    @Test fun fingerprintMatchesTheComputerSide() = assertEquals("47DEQpj8HBSa-_TImW-5JA", fingerprintOf(ByteArray(0)))
}
