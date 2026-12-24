package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;

public class LiveEventsTest {
    /** A stream that gives one piece per read; reading on before the last piece was handed over is a mistake. */
    private static final class Pieces extends InputStream {
        final List<byte[]> left = new ArrayList<>();
        final List<String> got;
        int given;

        Pieces(List<String> got, byte[]... pieces) {
            this.got = got;
            for (byte[] p : pieces) left.add(p);
        }

        @Override public int read() { throw new AssertionError("one byte at a time"); }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            assertEquals("a piece was kept back", given, got.size());
            if (left.isEmpty()) return -1;
            byte[] p = left.remove(0);
            System.arraycopy(p, 0, b, off, p.length);
            given++;
            return p.length;
        }
    }

    @Test
    public void aShortEventIsHandedOnBeforeTheNextOneComes() throws IOException {
        List<String> got = new ArrayList<>();
        LiveEvents.pump(new Pieces(got, "data: a\n\n".getBytes(StandardCharsets.UTF_8), "data: ğ\n\n".getBytes(StandardCharsets.UTF_8)), t -> {
            got.add(t);
            return true;
        });
        assertEquals(List.of("data: a\n\n", "data: ğ\n\n"), got);
    }

    @Test
    public void nothingIsReadOnceThePageHasClosedIt() throws IOException {
        List<String> got = new ArrayList<>();
        Pieces in = new Pieces(got, "one".getBytes(StandardCharsets.UTF_8), "two".getBytes(StandardCharsets.UTF_8));
        LiveEvents.pump(in, t -> {
            got.add(t);
            return false;
        });
        assertEquals(1, in.left.size());
    }

    @Test
    public void thePagesScriptKnowsTheAccountsTwoAddresses() throws IOException {
        String js = new String(Files.readAllBytes(Paths.get("src/main/assets/" + LiveEvents.ASSET)), StandardCharsets.UTF_8);
        assertTrue(js.contains("\"" + AccountHome.ORIGIN + "\", \"" + AccountHome.CLOUD_ORIGIN + "\""));
    }
}
