"""Phone notifications: only the newest READ_LIMIT notifications are read from the phone. With more than that on the
phone, an older one dropped out of the list and came back in when a newer one was dismissed, and it was spoken again
as if it were new."""

from __future__ import annotations

from alice.home import phone_watch as pw
from alice.home.phone_watch import PhoneWatch


def msg(i):
    return {"app": "com.whatsapp", "title": f"Kişi {i}", "text": f"mesaj {i}"}


def make():
    sent = []
    return PhoneWatch(lambda x: sent.append(x.body) or True, read=lambda: [], clock=lambda: 0.0), sent


def test_old_notification_coming_back_into_a_cut_list_is_not_spoken_again():
    w, sent = make()
    phone = [msg(i) for i in range(pw.READ_LIMIT + 1)]  # 16 on the phone, oldest first
    w.handle(phone[-pw.READ_LIMIT:], 0)  # first read: the newest 15, msg 0 is cut off
    phone.append(msg(99))
    w.handle(phone[-pw.READ_LIMIT:], 100)  # a new message pushes msg 1 out of the list
    assert sent == ["WhatsApp, Kişi 99: mesaj 99"]
    phone.remove(msg(99))  # dismissed on the phone: msg 1 comes back into the list
    w.handle(phone[-pw.READ_LIMIT:], 200)
    assert sent == ["WhatsApp, Kişi 99: mesaj 99"]


def test_dismissed_and_posted_again_is_new_when_the_whole_list_was_read():
    w, sent = make()
    item = msg(1)
    w.handle([], 0)
    w.handle([item], 100)
    w.handle([], 200)  # the list is short, so it was really dismissed
    w.handle([item], 300)
    assert sent == ["WhatsApp, Kişi 1: mesaj 1"] * 2


def test_memory_of_cut_lists_is_bounded():
    w, _ = make()
    w.handle([], 0)
    for r in range(30):
        w.handle([msg(r * 100 + i) for i in range(pw.READ_LIMIT)], 100 + r * 100)
    assert len(w.seen) == pw.SEEN_MAX
    newest = {(m["app"], m["title"], m["text"]) for m in (msg(2900 + i) for i in range(pw.READ_LIMIT))}
    assert newest <= set(w.seen)  # the latest list is always remembered
