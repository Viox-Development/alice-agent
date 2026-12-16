"""#1074: after almost every answer ALICE posted one or two more messages: a "Düzeltme:" (Correction:) message that only
repeated the answer it had just checked, and the reply to the memory vault's receipt/knowledge reminder ("the lesson is
already in Kurallar.md, no separate knowledge note is needed"). Both follow-ups now run without reaching the chat.
#1074 again: the one "Correction:" line kept for a claim the check marked wrong still came as its own bubble, became
the chat's summary in the side panel, and was itself wrong. Nothing the check writes reaches the chat any more."""

from alice.agent import NullUI
from tests.conftest import tool_call
from tests.test_agent import make_agent


class _RecUI(NullUI):
    """Records what reaches the chat: streamed text, finished bubbles and tool steps."""

    def __init__(self):
        super().__init__("y")

    def stream_end(self, text, source):
        self.events.append(("end", text))


def _agent(script, workdir, **cfg):
    agent, provs, _ui = make_agent(script, workdir, **cfg)
    agent.ui = ui = _RecUI()
    return agent, ui


def _shown(ui):
    return [e[1] for e in ui.events if e[0] in ("delta", "end") and e[1]]


def _bubbles(ui):
    return [e[1] for e in ui.events if e[0] == "end" and e[1]]


def _steps(ui):
    return [e[1] for e in ui.events if e[0] == "tool"]


def _vault(agent, reminder="Write the receipt for this work."):
    """A memory vault whose Stop asks for one reminder round, as beyin's Stop does when no receipt was written."""
    agent.kasa = True
    agent._kasa_context = lambda text: ""
    agent._kasa_edit = lambda *a, **k: None
    agent.refresh_memory = lambda *a, **k: None
    calls = []

    def stop(continued):
        calls.append(continued)
        return "" if continued else reminder

    agent._kasa_stop = stop
    return calls


def test_a_check_that_rewrites_the_answer_as_a_correction_shows_nothing(workdir):
    """The screenshot in #1074: the model checked, found the answer right, and still wrote a whole message starting
    with "Düzeltme:" that repeated it. Without the marker for a real mistake nothing is shown."""
    reply = ("Düzeltme: Bunları kendim kontrol ettim ve doğrular:\n* Dosya kuruldu.\n* Klasör hazır.\n"
             "Doğrulayamadıklarım: yok.")
    script = [tool_call("list_dir", {"path": "."}), "Klasör hazır, kuruldu.", '{"unsupported": ["kuruldu"]}',
              tool_call("list_dir", {"path": "."}, cid="c2"), reply]
    agent, ui = _agent(script, workdir, verify_claims=True)
    assert agent.run_turn("kur") == "Klasör hazır, kuruldu."
    assert _bubbles(ui) == ["Klasör hazır, kuruldu."]
    assert all("Düzeltme" not in t for t in _shown(ui))
    assert not any(m.get("_nudge") for m in agent.messages)
    assert agent.messages[-1]["content"] == "Klasör hazır, kuruldu."


def test_the_checks_tool_steps_do_not_show(workdir):
    script = [tool_call("list_dir", {"path": "."}), "Klasör hazır, kuruldu.", '{"unsupported": ["kuruldu"]}',
              tool_call("list_dir", {"path": "."}, cid="c2"), "NO_CHANGE"]
    agent, ui = _agent(script, workdir, verify_claims=True)
    agent.run_turn("kur")
    assert _steps(ui) == ["list_dir"]  # the answer's own step; the check's look is not a step in the chat


def _real_mistake(workdir, stream=True):
    reply = ("WRONG: Klasörde Sonora-Setup.exe yok, indirme olmamış.\n"
             "Ayrıntılar: list_dir boş döndü, tekrar baktım, yine boş.")
    script = [tool_call("list_dir", {"path": "."}), "Sonora-Setup.exe indirildi.",
              '{"unsupported": ["Sonora-Setup.exe indirildi"]}', reply]
    agent, ui = _agent(script, workdir, verify_claims=True)
    agent.stream = stream
    return agent, ui, agent.run_turn("sonorayı indir")


def test_a_check_marked_wrong_shows_no_second_bubble(workdir):
    """The screenshot: "Correction: Android düzeltmesi 03:25'te değil ..." came as its own bubble under the answer."""
    for stream in (True, False):
        agent, ui, out = _real_mistake(workdir, stream)
        assert out == "Sonora-Setup.exe indirildi."
        assert _bubbles(ui) == ["Sonora-Setup.exe indirildi."]
        assert all(w not in t for t in _shown(ui) for w in ("Correction", "Düzeltme", "WRONG", "Klasörde", "Ayrıntılar"))
        assert sum(1 for e in ui.events if e[0] == "start") == 2  # the answer's two rounds, none for the check


def test_a_check_marked_wrong_never_becomes_the_chats_last_message(workdir):
    """The side panel's Main chat card shows the last reply as the chat's summary: it showed the Correction line."""
    agent, ui, out = _real_mistake(workdir)
    assert agent.messages[-1]["role"] == "assistant"
    assert agent.messages[-1]["content"] == "Sonora-Setup.exe indirildi."
    assert not any(m.get("_nudge") for m in agent.messages)
    assert all("WRONG" not in str(m.get("content")) for m in agent.messages)


def test_the_correction_text_is_gone_from_the_app():
    import json
    from pathlib import Path

    import alice
    root = Path(alice.__file__).parent
    tr = json.loads((root / "locales" / "tr.json").read_text(encoding="utf-8"))
    assert not [k for k in tr if k.startswith("Correction")]
    assert "Correction: {fix}" not in (root / "agent.py").read_text(encoding="utf-8")


def test_the_check_note_says_nothing_it_writes_is_shown(workdir):
    script = [tool_call("list_dir", {"path": "."}), "Kuruldu.", '{"unsupported": ["Kuruldu"]}', "NO_CHANGE"]
    agent, provs, _ui = make_agent(script, workdir, verify_claims=True)
    agent.run_turn("kur")
    notes = [str(m.get("content")) for c in provs["a"].calls for m in c["messages"]
             if "no basis in the tool results" in str(m.get("content"))]
    assert notes and "NO_CHANGE" in notes[0] and "nothing you write in reply to this note is shown" in notes[0]
    assert "WRONG" not in notes[0] and "under your answer" not in notes[0]


def test_the_reply_to_the_vault_reminder_stays_out_of_the_chat(workdir):
    """The vault's Stop asked for a receipt or knowledge note; the model's answer to that ("the lesson is already a
    rule in Kurallar.md, no knowledge note needed") came as a new message after every answer."""
    script = ["Tamam, ayarladım.",
              tool_call("write_file", {"path": "receipt.md", "content": "r"}),
              "Ders zaten kalıcı kural olarak Kurallar.md'de duruyor, ayrı knowledge notu gerekmiyor."]
    agent, ui = _agent(script, workdir)
    calls = _vault(agent)
    assert agent.run_turn("şunu ayarla") == "Tamam, ayarladım."
    assert calls == [False, True]
    assert _bubbles(ui) == ["Tamam, ayarladım."]
    assert all("Kurallar.md" not in t for t in _shown(ui))
    assert _steps(ui) == []  # the receipt's write is not a step in the chat
    assert (workdir / "receipt.md").exists()  # the bookkeeping itself still ran
    assert not any(m.get("_nudge") for m in agent.messages)
    assert agent.messages[-1] == {**agent.messages[-1], "role": "assistant", "content": "Tamam, ayarladım."}


def test_a_message_sent_during_the_vault_round_is_answered_in_the_chat(workdir):
    """The user writes while the hidden round runs: the reply to them is a normal answer, not hidden."""
    script = ["Tamam.", tool_call("list_dir", {"path": "."}), "Evet, klasör boş."]
    agent, ui = _agent(script, workdir)
    _vault(agent)
    real = agent._run_tools

    def run_tools(calls):
        real(calls)
        agent._inbox.append(("klasör boş mu?", []))

    agent._run_tools = run_tools
    out = agent.run_turn("bak")
    assert "Evet, klasör boş." in _bubbles(ui)
    assert out == "Evet, klasör boş."
