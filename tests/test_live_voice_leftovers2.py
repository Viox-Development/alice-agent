"""Small fixes of the live voices: the prompt names only declared tools, ChatGPT voice gets the memory vault, and
"Prepare ahead" reads the screen for the call that uses it."""

from __future__ import annotations

import json
import threading

from alice.voice.live import only_declared


def test_the_how_to_loses_sentences_about_missing_tools_and_keeps_the_users_words():
    from alice.prompts import COMPUTER, SYSTEM_PROMPT

    system = "\n".join([SYSTEM_PROMPT, COMPUTER, "- Shell for run_command: bash", "Always tell me before run_command."])
    hidden = {"run_command", "write_file", "load_tools", "read_file", "edit_file"}
    text = only_declared(system, hidden)
    assert "Always tell me before run_command." in text  # the user's own line
    for name in hidden:
        assert name not in text.replace("Always tell me before run_command.", "")
    assert "Loadable tools\" at the end" not in text
    assert "Read a file before editing it." in text and "# Using the computer" in text


def test_chatgpt_voice_gets_the_memory_vault_without_asking_for_an_answer(monkeypatch, tmp_path):
    import queue

    from tests.test_live_chatgpt import FakeWS, RecordingOut, make_session

    monkeypatch.setattr("alice.telemetry.clocks.default_trace_dir", lambda: tmp_path)
    ws = FakeWS([{"type": "session.created"}, {"type": "input_audio_buffer.speech_started"},
                 {"type": "input_audio_buffer.speech_stopped"},
                 {"type": "conversation.item.input_audio_transcription.completed", "transcript": "what did Deniz like"},
                 {"type": "response.done", "response": {"status": "completed"}}])
    s = make_session()
    s.agent.kasa = True
    s.agent._kasa_context = lambda t: "Deniz likes green tea. " + "x" * 9000
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001 - no network call
    s._out_factory = RecordingOut
    s.converse("", queue.Queue(), threading.Event())
    for t in threading.enumerate():
        if t.name == "alice-rt-kasa":
            t.join(5)
    sent = [m if isinstance(m, dict) else json.loads(m) for m in ws.sent]
    notes = [m for m in sent if "Deniz likes green tea" in json.dumps(m)]
    assert len(notes) == 1 and notes[0]["type"] == "conversation.item.create"
    assert len(notes[0]["item"]["content"][0]["text"]) <= 4000
    assert not any(m.get("type") == "response.create" for m in sent)


def test_prepare_ahead_reads_the_screen_while_the_user_is_still_talking(monkeypatch, tmp_path):
    from tests.test_voice_stream_pipeline import _live

    script = [{"serverContent": {"inputTranscription": {"text": "click the blue button"}}},
              {"toolCall": {"functionCalls": [{"id": "c1", "name": "windows", "args": {}}]}}]
    s, ws, ran, q = _live(monkeypatch, tmp_path, script, live_prepare=True)
    heard: list[str] = []
    monkeypatch.setattr(s, "_prepare_screen", heard.append)
    s.converse("hi", q.Queue(), threading.Event())
    assert "click the blue button" in heard
