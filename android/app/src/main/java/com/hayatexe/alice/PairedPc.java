package com.hayatexe.alice;

/**
 * Which PC a pairing address names (#1284): the same PC keeps the chats the phone holds for it; another PC, or no PC
 * any more, means the phone's copies of the old one's chats go (PhoneUi.forgetPageData). Pure, so it is unit tested.
 */
final class PairedPc {
    private PairedPc() {}

    /** The PC part of a pairing address (Prefs.lanUrl: base + "/m?t=" + key + optional "&r=" relay): its address and
     *  key. The relay can change for the same PC. */
    static String identity(String url) {
        if (url == null) return "";
        String u = url.trim();
        int relay = u.indexOf("&r=");
        return relay >= 0 ? u.substring(0, relay) : u;
    }

    /** A pairing replaced an earlier one with a different PC (or a new key for it). */
    static boolean replaced(String before, String after) {
        String b = identity(before);
        return !b.isEmpty() && !b.equals(identity(after));
    }
}
