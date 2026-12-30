package com.cyberworker.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SaverTest {
    @Test fun cleansNamesAndKeepsTheExtension() {
        assertEquals("a b.mp4", cleanName("a/b.mp4"))
        assertEquals("video.mp4", cleanName("  "))
        val long = cleanName("长".repeat(200) + ".mp4")
        assertEquals(120, long.length)
        assertTrue(long.endsWith(".mp4"))
    }

    @Test fun aNumberedCopyIsTheSameFile() {
        assertTrue(sameFile("第34集.mp4", "第34集.mp4"))
        assertTrue(sameFile("第34集 (1).mp4", "第34集.mp4"))
        assertFalse(sameFile("第35集.mp4", "第34集.mp4"))
    }
}
