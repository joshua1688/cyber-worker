package com.cyberworker.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HintsTest {
    @Test fun `takes the link out of shared words`() {
        assertEquals("https://b23.tv/abc", firstLink("【海贼王 第1集】 https://b23.tv/abc。快看"))
        assertEquals("http://a.com/x?y=1", firstLink("看这个(http://a.com/x?y=1)"))
        assertEquals("https://v.douyin.com/i/", firstLink("复制打开抖音https://v.douyin.com/i/，看看"))
        assertNull(firstLink("没有网址 a.com"))
    }

    @Test fun `knows screenshots by folder or name`() {
        assertTrue(isScreenshot("Pictures/Screenshots/", "1.png"))
        assertTrue(isScreenshot("DCIM/", "Screenshot_2026.jpg"))
        assertTrue(isScreenshot("DCIM/截屏/", "1.jpg"))
        assertFalse(isScreenshot("DCIM/Camera/", "IMG_1.jpg"))
    }

    @Test fun `waits longer and longer up to two minutes`() {
        assertEquals(listOf(2000L, 4000L, 8000L), (1..3).map(::retryAfter))
        assertEquals(120_000L, retryAfter(50))
    }
}
