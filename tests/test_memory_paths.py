"""alice/memory.py: small helpers, notes, chats, follow-ups, digest replies, Dream and the shared memory object."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice import memory as m
from alice.memory import Episode, LongMemory


@pytest.fixture
def mem(tmp_path):
    db = LongMemory(":memory:", {}, notes_root=tmp_path / "notes")
    yield db
    db.close()


# --------------------------------------------------------------------- helpers
def test_past_event_and_kind_to_type():
    assert m.past_event("şarkısını açtı.") and not m.past_event("her gün koşar")
    assert m.kind_to_type("project", "x") == "project"
    assert m.kind_to_type("tercih", "bana hep kısa cevap ver") in ("feedback", "user")


def test_episode_line_is_clipped():
    e = Episode(1, time.time(), "", "u" * 400, "r" * 50)
    line = e.line(width=100)
    assert line.endswith("…") and "Kullanıcı:" in line


def test_day_helpers_reject_bad_values():
    assert m._parse_day(None) is None and m._parse_day("  ") is None and m._parse_day("yarın") is None
    assert m._day_start(5) is None and m._day_start("") is None and m._day_start("dün") is None
    assert m._day_start("2026-10-23") == pytest.approx(time.mktime((2026, 10, 23, 0, 0, 0, 0, 0, -1)))


def test_parse_json_non_object():
    assert m.parse_json("[1, 2]") == {} and m.parse_json("{bozuk") == {} and m.parse_json("") == {}


def test_worth_asking():
    note = SimpleNamespace(title="Kahve", name="kahve-tercihi", description="sade kahve", body="sade içer")
    assert m._worth_asking("bugün hava nasıl olacak acaba", [])
    assert not m._worth_asking("?", [note])
    assert m._worth_asking("kahve", [note])
    assert not m._worth_asking("film", [note])


# ----------------------------------------------------------------------- notes
def test_remember_empty_raises(mem):
    with pytest.raises(ValueError):
        mem.remember("   ")


def test_remember_name_clash_gets_suffix(mem):
    first, _ = mem.remember("kullanıcı sabah kahvesini sade içer")
    mem.book().save(first + "-x", "d", "user", "başka", title="t")
    other, new = mem.remember("kullanıcının köpeği Karabaş adında bir golden")
    assert new and other != first


def test_project_scope_needs_repo(mem, tmp_path):
    with pytest.raises(ValueError):
        mem.book("proje", tmp_path)


def test_forget_and_forget_matching(mem):
    name, _ = mem.remember("kullanıcının en sevdiği oyun DCS World")
    gone, hits = mem.forget_matching("DCS World")
    assert [n.name for n in gone] == [name] and len(hits) == 1
    assert mem.forget("yok-boyle-not") is None


def test_search_notes_exact_phrase(mem):
    mem.remember("kullanıcının plakası 06 ABC 123")
    assert mem.search_notes("abc 123")


def test_import_markdown(mem, tmp_path):
    p = tmp_path / "memory.md"
    p.write_text("# başlık\n* kullanıcı Ankara'da yaşıyor _(2026-01-02)_\n- kullanıcı çay sever\nnot satırı\n* \n",
                 encoding="utf-8")
    mem.import_markdown(p)
    texts = " ".join(n.body for n in mem.all_notes())
    assert "Ankara" in texts and "çay" in texts and "2026-01-02" not in texts


# ----------------------------------------------------------------------- chats
def test_add_reply(mem):
    assert mem.add_reply(1, "  ") is False
    assert mem.add_reply(999, "cevap") is False
    eid = mem.record("selam", "")
    assert mem.add_reply(eid, "merhaba") is True
    assert mem.recent(1)[0].reply == "merhaba"


def test_long_chat_text_keeps_head_and_tail(mem):
    base = time.time() - 3600
    group = [Episode(i, base + i, "", f"soru {i}", f"cevap {i}" if i % 2 else "") for i in range(10)]
    text = mem._session_text(group, turns=4)
    assert "soru 0" in text and "soru 9" in text and "6 tur daha" in text and "soru 5" not in text


def test_search_chats_filters_by_time(mem):
    mem.record("Unity projesini yedekledim mi", "evet, D diskinde")
    assert "nothing about" in mem.search_chats("Unity yedek", after=time.time() + 60)
    assert "nothing about" in mem.search_chats("Unity yedek", before=time.time() - 3600)


# ------------------------------------------------------------------- followups
def test_followups(mem):
    with pytest.raises(ValueError):
        mem.add_followup("   ")
    fid = mem.add_followup("sınav sonucu", time.time() + 86400, kind="garip")
    assert mem.followups()[0].kind == "ask"
    assert mem.done_followup(fid) is not None and mem.done_followup(999) is None


# ---------------------------------------------------------------------- digest
def chat(mem, n=3, ago=3 * 3600):
    base = time.time() - ago
    for i in range(n):
        mem.db.execute("INSERT INTO episodes (ts, channel, user, reply, terms) VALUES (?, ?, ?, ?, '')",
                       (base + i * 60, "ses", f"bugün matematik sınavına çalıştım, konu türev {i}", "iyi"))
    mem.db.commit()


@pytest.mark.parametrize("reply", [
    '{"summary": "Türev çalıştı.", "done": 5, "followups": {"text": "x"}}',
    '{"summary": "Türev çalıştı.", "done": ["a", 1], "followups": ["metin", {"text": 3}, '
    '{"text": "sonuç ne oldu", "kind": "ask"}, {"text": "açık iş"}, {"text": " ", "due": "2026-12-20"}]}',
])
def test_digest_odd_replies_summarize_once(tmp_path, reply):
    mem = LongMemory(":memory:", {}, lambda p: reply, notes_root=tmp_path / "notes")
    chat(mem)
    assert mem.digest(force=True) == 1
    assert len(mem.summaries(10)) == 1
    assert mem.digest(force=True) == 0  # marked as digested: not summarized again
    assert len(mem.summaries(10)) == 1
    mem.close()


def test_digest_long_transcript_is_cut(tmp_path):
    seen = []
    mem = LongMemory(":memory:", {}, lambda p: seen.append(p) or '{"summary": "uzun"}', notes_root=tmp_path / "n")
    base = time.time() - 3 * 3600
    for i in range(20):
        mem.db.execute("INSERT INTO episodes (ts, channel, user, reply, terms) VALUES (?, '', ?, ?, '')",
                       (base + i * 30, "x" * 600, "y" * 400))
    mem.db.commit()
    mem.digest(force=True)
    assert seen and seen[0].count("User:") < 20
    mem.close()


# ------------------------------------------------------------------- shared
def test_shared_memory_adds_extractor_later(monkeypatch):
    m._shared.clear()
    cfg = SimpleNamespace(data={"memory": {}})
    first = m.shared_memory(cfg)
    assert first is not None and first.extractor is None
    router = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(message={"content": "{}"}))
    again = m.shared_memory(cfg, router)
    assert again is first and first.extractor is not None and first.synthesizer is not None
    m._shared.clear()
    first.close()


def test_shared_memory_disabled():
    m._shared.clear()
    assert m.shared_memory(SimpleNamespace(data={"memory": {"enabled": False}})) is None


def test_attach_memory_survives_broken_file(monkeypatch):
    def boom(*a):
        raise RuntimeError("bozuk db")

    monkeypatch.setattr(m, "shared_memory", boom)
    agent = SimpleNamespace(config=None, router=None)
    assert m.attach_memory(agent, "ses") is None and agent.memory is None


def test_profile_text(tmp_path, monkeypatch):
    assert m.profile_text(tmp_path) == ""
    (tmp_path / "memory.md").write_text("", encoding="utf-8")
    monkeypatch.setattr(m, "shared_memory", lambda: None)
    assert m.profile_text(tmp_path) == ""


def test_extractor_falls_back_without_json_mode():
    calls = []

    def chat(role, msgs, **kw):
        calls.append(kw)
        if "response_format" in kw:
            raise RuntimeError("no json mode")
        return SimpleNamespace(message={"content": None})

    ex = m.make_extractor({}, SimpleNamespace(chat=chat))
    assert ex("p") == "" and len(calls) == 2


# ------------------------------------------------------------- record lines
def test_fact_and_hit_lines(mem):
    f = m.Fact(3, "tercih", "sade kahve", 0.0, 0.0)
    assert f.line().startswith("#3 (") and f.line().endswith("sade kahve")
    e = Episode(1, time.time(), "", "selam", "")
    assert m.Hit(0.5, e).line() == e.line()


def test_parse_json_bad_object():
    assert m.parse_json("cevap: {bozuk}") == {}


# ------------------------------------------------------------------- setup
def test_wal_failure_is_ignored(tmp_path, monkeypatch):
    real = m.sqlite3.connect

    class Conn:
        def __init__(self, *a, **k):
            self._c = real(*a, **k)

        def execute(self, sql, *a):
            if sql.startswith("PRAGMA journal_mode"):
                raise m.sqlite3.DatabaseError("no wal")
            return self._c.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(self._c, name)

    monkeypatch.setattr(m.sqlite3, "connect", Conn)
    db = LongMemory(tmp_path / "m.db", {}, notes_root=tmp_path / "notes")
    assert db.recent(1) == []
    db.close()


def test_open_survives_migration_error(monkeypatch):
    def boom(self):
        raise RuntimeError("full")

    monkeypatch.setattr(LongMemory, "migrate_facts", boom)
    db = LongMemory.open(SimpleNamespace(data={"memory": {}}))
    assert db is not None
    db.close()


def facts_row(mem, text, kind="tercih", source=""):
    mem.db.execute("INSERT INTO facts (created, updated, kind, text, source) VALUES (?, ?, ?, ?, ?)",
                   (time.time(), time.time(), kind, text, source))
    mem.db.commit()


def test_migrate_facts_bad_ids_meta(mem):
    facts_row(mem, "kullanıcı sabahları koşuya çıkar")
    mem._meta("notes_migrated_ids", "bozuk")
    assert mem.migrate_facts() == 1


# ------------------------------------------------------------------- books
def test_all_books_lists_project_books(mem):
    base = mem.notes.root.parent / "projects"
    (base / "oyun" / "memory").mkdir(parents=True)
    (base / "oyun" / "memory" / "not.md").write_text("x", encoding="utf-8")
    (base / "bos" / "memory").mkdir(parents=True)
    (base / "dosya").write_text("", encoding="utf-8")
    (base / "gunluk" / "memory" / "logs").mkdir(parents=True)
    roots = [b.root.parent.name for b in mem.all_books()[1:]]
    assert roots == ["gunluk", "oyun"]


def test_project_scope_book_and_find_note(mem, tmp_path, monkeypatch):
    proj = SimpleNamespace(root=tmp_path / "p", scope="proje", get=lambda k: None)
    monkeypatch.setattr(mem, "books", lambda cwd=None: [mem.notes, proj])
    assert mem.book("proje", tmp_path) is proj
    name, _ = mem.remember("kullanıcı Unity ile oyun geliştirir")
    assert mem.find_note(f"proje:{name}", tmp_path) == (None, None)
    b, n = mem.find_note(f"genel:{name}", tmp_path)
    assert b is mem.notes and n.name == name


def test_similar_note_skips_empty(mem):
    assert mem._similar_note("?!", mem.notes) is None
    mem.book().save("bos", "a", "user", "?!", title="")
    assert mem._similar_note("kahve sever", mem.notes) is None


def test_forget_matching_unsure(mem):
    mem.remember("kullanıcının kedisi Tekir")
    mem.remember("kullanıcının kedisi mama seçer, Tekir adlı")
    gone, hits = mem.forget_matching("kedisi Tekir")
    assert gone == [] and len(hits) == 2


def test_search_notes_adds_exact_phrase(mem, monkeypatch):
    mem.remember("kullanıcının plakası 06 ABC 123")
    monkeypatch.setattr("alice.memdir.keyword_relevant", lambda *a, **k: [])
    assert [n.body for n in mem.search_notes("06 abc")] == ["kullanıcının plakası 06 ABC 123"]


class Busy:
    """A lock someone else holds."""

    def acquire(self, *a, **k):
        return False

    def locked(self):
        return True


class Emb:
    available = True

    def __init__(self, fail_query=False):
        self.fail_query = fail_query

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def query(self, text):
        if self.fail_query:
            raise RuntimeError("quota")
        return [1.0, 0.0]


def test_remember_name_taken_by_other_note(mem):
    from alice.memdir import slugify

    text = "kullanıcı her cumartesi halı saha maçına gider"
    taken = slugify(f"{m.kind_to_type('fact', text)}-her cumartesi halı saha maçına")
    mem.book().save(taken, "uzay", "user", "roket motoru", title="t")
    name, new = mem.remember(text)
    assert new and name == f"{taken}-2"


# ---------------------------------------------------------------- vectors
def test_index_pending_needs_embedder_and_lock(mem):
    assert mem.index_pending() == 0
    mem.embedder = Emb()
    mem._index_lock = Busy()
    assert mem.index_pending(wait=False) == 0


def test_index_pending_embeds_old_facts(mem):
    facts_row(mem, "kullanıcı sade kahve içer")
    mem.embedder = Emb()
    assert mem.index_pending() == 1
    assert mem._embed_text("fact", 999) is None


def test_semantic_without_vectors_or_query(mem):
    mem.embedder = Emb()
    assert mem._semantic("kahve", ["episode"]) == {}
    mem.record("kahve içtim", "afiyet olsun")
    mem.index_pending()
    mem.embedder = Emb(fail_query=True)
    assert mem._semantic("kahve", ["episode"]) == {}


def test_search_excludes_recent(mem):
    now = time.time()
    mem.add_summary(now - 600, now - 300, "Unity projesinin yedeği alındı", "")
    mem.record("Unity projesinin yedeği alındı mı", "evet")
    assert mem.search("Unity projesinin yedeği", exclude_after=now - 1000) == []


# ------------------------------------------------------------------ chats
def test_search_chats_one_entry_per_chat_and_limit(mem):
    base = time.time() - 7200
    for i, t in enumerate([0, 60, 3600, 3660]):
        mem.db.execute("INSERT INTO episodes (ts, channel, user, reply, terms) VALUES (?, '', ?, '', ?)",
                       (base + t, f"Unity oyun yedeği {i}", " ".join(m.terms(f"Unity oyun yedeği {i}"))))
    mem.db.commit()
    both = mem.search_chats("Unity oyun yedeği", limit=5)
    assert both.count("## ") == 2
    assert mem.search_chats("Unity oyun yedeği", limit=1).count("## ") == 1


def test_recall_empty_and_with_summary(mem):
    assert mem.recall("   ") == ""
    now = time.time()
    mem.add_summary(now - 7200, now - 3600, "DCS World F-16 görevini bitirdik, iniş zor geldi", "")
    out = mem.recall("DCS World F-16 görevini bitirdik iniş", use_model=False)
    assert "From past conversations" in out


# ------------------------------------------------------------ digest/learn
def test_maybe_digest_starts_thread(tmp_path, monkeypatch):
    started = []

    class T:
        def __init__(self, target, daemon, name):
            started.append(name)

        def start(self):
            pass

    monkeypatch.setattr(m.threading, "Thread", T)
    db = LongMemory(":memory:", {}, lambda p: "{}", notes_root=tmp_path / "n")
    db._last_digest_check = -1e9
    chat(db)
    db.maybe_digest()
    assert started == ["alice-memory-digest"]
    db.close()


def test_learn_explicit_note_error_is_quiet(mem, monkeypatch):
    def full(*a, **k):
        raise RuntimeError("full")

    monkeypatch.setattr(mem, "remember", full)
    mem.learn("bunu hatırla: annemin doğum günü mart ayında", background=False)


def test_learn_background_thread(tmp_path, monkeypatch):
    started = []

    class T:
        def __init__(self, target, args, daemon, name):
            started.append(name)

        def start(self):
            pass

    db = LongMemory(":memory:", {"extract_every": 1}, lambda p: "{}", notes_root=tmp_path / "n")
    db.digest_enabled = False
    monkeypatch.setattr(m.threading, "Thread", T)
    db.learn("bugün yeni bir oyun aldım")
    assert started == ["alice-memory"]
    db.close()


def test_extract_busy_and_no_turns(mem):
    mem.extractor = lambda p: "{}"
    assert mem._extract() == []
    mem._learn_lock = Busy()
    assert mem._extract() == []


def test_extract_in_repo_with_forgotten_and_saves(tmp_path, monkeypatch):
    prompts = []
    reply = '{"save": [{"name": "kahve", "description": "kahve tercihi", "type": "user", "content": "sade içer"}]}'
    db = LongMemory(":memory:", {}, lambda p: prompts.append(p) or reply, notes_root=tmp_path / "n")
    monkeypatch.setattr("alice.memdir.project_root", lambda cwd: tmp_path / "oyunum")
    monkeypatch.setattr(db, "books", lambda cwd=None: [db.notes])
    db._tombstone("kullanıcının eski adresi")
    db.record("kahvemi sade içerim", "tamam")
    done = db._extract(cwd=tmp_path)
    assert done and "(oyunum)" in prompts[0] and "eski adresi" in prompts[0]
    db.close()


# ------------------------------------------------------------- profile/export
def test_profile_near_limit_and_project_label(mem, monkeypatch):
    monkeypatch.setattr(type(mem.notes), "near_limit", lambda self: True)
    assert "near its limit" in mem.profile()
    assert m.project_label(None) == "?"
    monkeypatch.setattr("alice.memdir.project_root", lambda cwd: SimpleNamespace(name="oyun"))
    assert m.project_label("x") == "oyun"


def test_export_lists_followups(mem):
    mem.add_followup("sınav sonucunu sor", time.time() + 3600)
    assert "# Follow-ups" in mem.export_markdown()


def test_extract_error_is_quiet(tmp_path):
    def boom(p):
        raise RuntimeError("quota")

    db = LongMemory(":memory:", {}, boom, notes_root=tmp_path / "n")
    db.record("kahvemi sade içerim", "tamam")
    assert db._extract() == []
    db.close()


# ---------------------------------------------------------------- apply_notes
def test_apply_notes_single_object_and_string_delete(mem):
    done = mem.apply_notes({"save": {"name": "kahve", "description": "kahve tercihi", "type": "user",
                                     "content": "sade içer"}})
    assert done and mem.notes.get("kahve") is not None
    mem.book().save("k", "tek harf", "user", "tek harf notu", title="k")
    done = mem.apply_notes({"delete": "kahve"})
    assert mem.notes.get("kahve") is None and mem.notes.get("k") is not None
    assert mem.apply_notes({"save": 5, "delete": 7}) == []


# --------------------------------------------------------------------- Dream
def dreamer(tmp_path, answer, **opts):
    db = LongMemory(":memory:", {"dream_sessions": 1, **opts}, lambda p: "{}", notes_root=tmp_path / "n")
    db.synthesizer = lambda p: answer
    return db


def test_maybe_dream_gates(tmp_path, monkeypatch):
    db = dreamer(tmp_path, "{}")
    monkeypatch.setattr(type(db.notes), "last_dream", lambda self: 0.0)
    db._last_dream_scan = time.monotonic()
    assert db.maybe_dream() is False  # scanned less than 10 minutes ago
    db._last_dream_scan = None
    db.record("şu an konuşuyoruz", "evet")
    assert db.maybe_dream() is False  # the only chat is still going
    assert db.maybe_consolidate() is False
    db.close()


def test_dream_busy(tmp_path):
    db = dreamer(tmp_path, "{}")
    db._dream_lock = Busy()
    assert db.dream() == ["another Dream is running"]
    db.close()


def test_dream_nothing_to_do(tmp_path):
    db = dreamer(tmp_path, "{}")
    assert db.consolidate() == []
    db.close()


def test_dream_reads_logs_followups_and_forgotten(tmp_path):
    seen = []
    db = dreamer(tmp_path, "")
    db.synthesizer = lambda p: seen.append(p) or '{"summary": "toparlandı", "index": "yeni"}'
    db.notes.append_log("bugün yeni bir oyuna başladı")
    db.add_followup("oyun bitti mi", None, kind="open")
    db._tombstone("eski telefon numarası")
    report = db.dream(force=True)
    assert seen and "Daily logs" in seen[0] and "Open follow-ups" in seen[0] and "eski telefon" in seen[0]
    assert any("toparlandı" in r for r in report)
    db.close()


def test_dream_index_too_big_is_repaired(tmp_path, monkeypatch):
    from alice.memdir import MemoryFull

    db = dreamer(tmp_path, '{"summary": "x", "index": "yeni", "save": [{"name": "kahve", "description": "kahve '
                           'tercihi", "type": "user", "content": "sade"}]}')
    db.notes.append_log("kahve sade")

    def full(self, text=""):
        raise MemoryFull("too long")

    monkeypatch.setattr(type(db.notes), "write_index", full)
    repaired = []
    monkeypatch.setattr(type(db.notes), "repair_index", lambda self: repaired.append(1) or True)
    report = db.dream(force=True)
    assert repaired and any("did not fit" in r for r in report)
    db.close()


def test_dream_without_index_repairs(tmp_path, monkeypatch):
    db = dreamer(tmp_path, '{"summary": "x"}')
    db.notes.append_log("bir şey oldu")
    monkeypatch.setattr(type(db.notes), "repair_index", lambda self: True)
    assert any("index repaired" in r for r in db.dream(force=True))
    db.close()


def test_synth_falls_back_to_fast_model(tmp_path):
    db = dreamer(tmp_path, "")

    def broken(p):
        raise RuntimeError("brain down")

    db.synthesizer = broken
    db.extractor = lambda p: '{"ok": 1}'
    assert db._synth("p") == '{"ok": 1}'
    db.close()


def test_forget_session_nothing_matches(mem):
    assert mem.forget_session("", ["yok"], time.time() - 60, time.time()) == {"episodes": 0, "summaries": 0}
