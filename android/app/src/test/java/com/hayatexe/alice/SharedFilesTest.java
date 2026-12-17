package com.hayatexe.alice;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.nio.charset.StandardCharsets;
import java.util.Base64;

/** Files ALICE sent, saved or opened on the phone (#1206): the names and types the app writes them with. */
public class SharedFilesTest {
    @Test
    public void aNameNeverLeavesItsFolder() {
        assertEquals("karsilastirma.html", SharedFiles.safeName("karsilastirma.html"));
        assertEquals("passwd", SharedFiles.safeName("../../etc/passwd"));
        assertEquals("evil.txt", SharedFiles.safeName("C:\\Users\\x\\evil.txt"));
        assertEquals("hidden", SharedFiles.safeName(".hidden"));
        assertEquals("a_b.txt", SharedFiles.safeName("a<>:\"|?*b.txt"));
        assertEquals("file", SharedFiles.safeName(""));
        assertEquals("file", SharedFiles.safeName(null));
        assertEquals("file", SharedFiles.safeName("..."));
        assertEquals("Türkçe rapor.pdf", SharedFiles.safeName("Türkçe rapor.pdf"));
    }

    @Test
    public void aLongNameKeepsItsExtension() {
        String n = SharedFiles.safeName("x".repeat(300) + ".html");
        assertEquals(120, n.length());
        assertTrue(n.endsWith(".html"));
    }

    @Test
    public void theTypeComesFromTheServerOrTheName() {
        assertEquals("text/html", SharedFiles.plainMime("text/html; charset=utf-8", "a.html"));
        assertEquals("image/png", SharedFiles.plainMime("", "a.PNG"));
        assertEquals("application/pdf", SharedFiles.plainMime("application/octet-stream", "r.pdf"));
        assertEquals("text/html", SharedFiles.plainMime(null, "page.htm"));
        assertEquals("application/octet-stream", SharedFiles.plainMime("", "noext"));
    }

    @Test
    public void theBytesComeFromBase64AndHaveALimit() {
        byte[] b = "merhaba".getBytes(StandardCharsets.UTF_8);
        assertArrayEquals(b, SharedFiles.decode(Base64.getEncoder().encodeToString(b)));
        assertThrows(IllegalArgumentException.class, () -> SharedFiles.decode(null));
        assertThrows(IllegalArgumentException.class, () -> SharedFiles.decode("%%%"));
    }
}
