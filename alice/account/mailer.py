"""Sign-in codes by e-mail, through the SMTP account in [server.mail].

A mail goes out from one background thread, so the page gets the same answer in the same time whether or not a mail
server is slow or an address is refused. The text holds nothing a stranger can choose (no device name): the server
mails whoever is typed into its page, and must not carry anyone's words to them.
"""

from __future__ import annotations

import logging
import queue
import re
import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from alice.account.settings import Mail

log = logging.getLogger(__name__)
TIMEOUT = 20
WAITING = 50  # mails that may wait; more than that means the mail server is down
_LOCAL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}")
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")

TEXT = {
    "en": ("Your ALICE Lumière code: {code}",
           "Your code for signing in to ALICE Lumière is\n\n    {code}\n\nIt works for {minutes} min, once, on the page that asked for"
           " it. Don't give it to anyone: nobody from ALICE will ever ask you for it.\n\nIf you didn't ask for a code, you"
           " can ignore this mail. Nobody can sign in without the code.\n"),
    "tr": ("ALICE Lumière kodun: {code}",
           "ALICE Lumière giriş kodun\n\n    {code}\n\n{minutes} dakika geçerli, bir kez ve yalnız kodu isteyen sayfada çalışır. Kimseye"
           " verme: ALICE'ten kimse senden bu kodu istemez.\n\nKod istemediysen bu maili yok sayabilirsin. Kod olmadan kimse"
           " giriş yapamaz.\n"),
}


BACKUP = {
    "en": ("A backup code of your ALICE Lumière account was used",
           "Somebody signed in to ALICE Lumière in a browser with your mail and one of your backup codes.\n\nIf that wasn't you,"
           " change the password of this mailbox now: whoever did it could read its mail. Then sign in to ALICE in a browser"
           " with your fingerprint or password, and sign out of every browser under Settings > Cloud and phone.\n"),
    "tr": ("ALICE Lumière hesabının yedek kodlarından biri kullanıldı",
           "Biri, mailin ve yedek kodlarından biriyle tarayıcıdan ALICE Lumière'e giriş yaptı.\n\nBunu sen yapmadıysan hemen bu"
           " mail kutusunun parolasını değiştir: bunu yapan kişi maillerini okuyabiliyor. Sonra parmak izin ya da parolanla"
           " tarayıcıdan ALICE'e gir ve Ayarlar > Bulut ve telefon'dan bütün tarayıcılardan çıkış yap.\n"),
}


LINKED = {
    "en": ("Google was added to your ALICE Lumière account",
           "Your ALICE Lumière account can now be signed in to with the Google account that has this address.\n\nIf that"
           " wasn't you, open ALICE, go to Settings > Cloud and phone, and remove Google there. Then change the password of"
           " this mailbox: whoever did it could read its mail.\n"),
    "tr": ("Google, ALICE Lumière hesabına eklendi",
           "ALICE Lumière hesabına artık bu adresi taşıyan Google hesabıyla da girilebilir.\n\nBunu sen yapmadıysan ALICE'i"
           " aç, Ayarlar > Bulut ve telefon'dan Google'ı kaldır. Sonra bu mail kutusunun parolasını değiştir: bunu yapan"
           " kişi maillerini okuyabiliyor.\n"),
}


def clean_address(text: object) -> str:
    """An e-mail address as it is written to and looked up: ASCII, one @, the domain in lower case; "" when it isn't
    one. The local part's case is dropped too: every provider in use treats it as the same mailbox."""
    if not isinstance(text, str) or len(text) > 254:
        return ""
    local, at, domain = text.strip().rpartition("@")
    labels = domain.split(".")
    if not at or not _LOCAL.fullmatch(local) or local[0] == "." or local[-1] == "." or ".." in local \
            or len(labels) < 2 or not all(_LABEL.fullmatch(x) for x in labels):
        return ""
    return f"{local}@{domain}".lower()


def same(address: str) -> str:
    """The one spelling an address is looked up by. Gmail reads past dots and
    whatever follows a plus, and googlemail.com is gmail.com: without this, one mailbox could have many accounts, and
    Google's spelling could miss the account a typed one made."""
    local, _, domain = address.partition("@")
    if domain not in ("gmail.com", "googlemail.com"):
        return address
    return f"{(local.partition('+')[0] or local).replace('.', '')}@gmail.com"


def mailbox(address: str) -> str:
    """The mailbox an address most likely stands for, for the limits only: "ada+1@…" and "ada+2@…" are one. Who has an
    account is decided by same()."""
    local, _, domain = same(address).partition("@")
    return f"{local.partition('+')[0] or local}@{domain}"


def hint(address: str) -> str:
    """What the owner is shown of an address: enough to know it, too little to write to it."""
    local, _, domain = address.partition("@")
    return f"{local[:1]}•••@{domain}"


class Mailer:
    def __init__(self, settings: Mail, smtp=None):
        self.settings = settings
        self._smtp = smtp or self._connect  # tests: a stand-in
        self._queue: queue.Queue[tuple[str, EmailMessage, bool]] = queue.Queue(WAITING)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed = threading.Event()

    def close(self) -> None:
        self._closed.set()

    def _connect(self):
        s = self.settings
        context = ssl.create_default_context()
        if s.port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.host, s.port, timeout=TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(s.host, s.port, timeout=TIMEOUT)
            server.starttls(context=context)  # raises when the server has no TLS: never a password in the clear
        if s.user:
            server.login(s.user, s.password)
        return server

    def message(self, address: str, code: str, lang: str, minutes: int = 10) -> EmailMessage:
        """A mail with a code; without one, the news that Google was added, or that a backup code was used ("backup")."""
        text = {"": LINKED, "backup": BACKUP}.get(code, TEXT)
        subject, body = text.get(lang, text["en"])
        m = EmailMessage()
        m["From"] = f"ALICE Lumière <{self.settings.sender}>"
        m["To"] = address
        m["Subject"] = subject.format(code=code)
        m["Date"] = formatdate(localtime=False)
        m["Message-ID"] = make_msgid(domain=self.settings.sender.rpartition("@")[2])
        m["Auto-Submitted"] = "auto-generated"
        m.set_content(body.format(code=code, minutes=minutes))
        return m

    def send(self, address: str, code: str, lang: str, really: bool = True, minutes: int = 10) -> bool:
        """Queue the mail. False when too many already wait (the mail server is down). really: False for one that is
        only made and then dropped, so that the time the answer takes doesn't say so."""
        try:
            self._queue.put_nowait((address, self.message(address, code, lang, minutes), really))
        except queue.Full:
            return False
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="alice-mail", daemon=True)
                self._thread.start()
        return True

    def _loop(self) -> None:
        idle = 0
        while not self._closed.is_set():
            try:
                address, message, really = self._queue.get(timeout=1)
                idle = 0
            except queue.Empty:
                idle += 1
                with self._lock:
                    if idle >= 60 and self._queue.empty():
                        self._thread = None
                        return
                continue
            if really:
                self._deliver(address, message)
            self._queue.task_done()

    def _deliver(self, address: str, message: EmailMessage) -> None:
        for attempt in (1, 2):
            try:
                server = self._smtp()
                try:
                    server.send_message(message, from_addr=self.settings.sender, to_addrs=[address])
                finally:
                    server.quit()
                break
            except (OSError, smtplib.SMTPException) as e:
                if attempt == 2 or isinstance(e, smtplib.SMTPRecipientsRefused):
                    # the kind of error only: an SMTP error's text repeats the address
                    log.warning("a sign-in mail couldn't be sent: %s", type(e).__name__)
                    break
