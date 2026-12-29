"""Provider failures shown to the user as sentences, with the raw text kept whole in a folded block (#1034)."""

from __future__ import annotations

from alice import i18n
from alice.app.reply_notify import preview
from alice.providers.explain import details, explain, model_label, one_line, reasons, reasons_text
from alice.providers.openai_compat import classify_error
from alice.providers.router import AllProvidersFailed
from tests.test_agent_internals import make_agent

# What the phone showed on 15 December: CLIProxy had no signed-in account for Claude.
PROXY_BODY = ('{"error":{"message":"auth_unavailable: no auth available (providers=claude, model=claude-opus-5-5; '
              'last upstream error: 401 invalid_grant: token has been revoked)","type":"server_error"}}')
PROXY_LINE = f"cliproxy-claude:claude-opus-5-5: {classify_error(503, PROXY_BODY)}"


def test_proxy_without_accounts_says_what_to_do():
    text = explain(PROXY_LINE.partition(": ")[2])
    assert "Sign in again in Connections" in text and "{" not in text and "auth_unavailable" not in text


def test_proxy_accounts_at_their_limit_is_a_wait_not_a_sign_in():
    busy = str(classify_error(503, '{"error":{"message":"auth_unavailable: no auth available (providers=claude; '
                                   'last upstream error: rate_limit_error"}}'))
    assert "usage limit" in explain(busy) and "Sign in again" not in explain(busy)


def test_every_kind_has_a_sentence():
    cases = {
        "cooling down (42 s)": "42 s",
        "no GROQ_API_KEY": "GROQ_API_KEY",
        "provider off (auth)": "Sign in again",
        "model not found": "model menu",
        "does not support tools": "tools",
        "request ~90000 tokens, model limit 8000": "too long",
        "request ~90000 tokens, this model earlier rejected anything over ~8000": "too long",
        "[auth] the service has disabled this account (Terms of Service); sign in with another": "disabled",
        "[auth] 401 Unauthorized": "API key",
        "[quota] You exceeded 50 requests per day": "tomorrow",
        "[quota] insufficient credits": "credit",
        "[rate_limit] slow down": "in a moment",
        "[not_found] no such model": "model menu",
        "[too_large] prompt is too long": "too long",
        "[server] 502 Bad Gateway": "on its side",
        "[network] timed out (ReadTimeout)": "internet",
        "[unreachable] could not connect (ConnectError)": "local service",
        "[garbled] the model produced garbled text": "garbled",
        '[bad_request] {"error":{"message":"messages: roles must alternate"}}': "roles must alternate",
    }
    for why, word in cases.items():
        assert word in explain(why), why


def test_an_unknown_reason_is_cut_at_a_word_not_mid_word():
    long = "[weird] " + " ".join(f"word{i}" for i in range(80))
    text = explain(long)
    assert text.endswith("…") and len(text) < 170
    assert text[:-1].split()[-1].startswith("word") and text[:-1].split()[-1][4:].isdigit()


def test_reasons_group_models_that_failed_the_same_way():
    out = reasons([PROXY_LINE, "cliproxy-claude:claude-sonnet-5-5: " + PROXY_LINE.partition(": ")[2],
                   "groq:llama: cooling down (12 s)"])
    lines = out.splitlines()
    assert len(lines) == 2 and lines[0].startswith("* claude-opus-5-5 (cliproxy-claude), claude-sonnet-5-5 (")
    assert "12 s" in lines[1]


def test_long_chains_are_capped_but_the_details_keep_every_line():
    errors = [f"p:m{i}: [weird] reason number {i}" for i in range(9)]
    assert reasons(errors).count("\n") == 6 and "3 more" in reasons(errors)
    assert all(e in details(errors) for e in errors)


def test_details_keep_the_raw_text_whole_and_fold_it():
    d = details([PROXY_LINE])
    assert d.startswith("<details><summary>Technical details</summary>") and d.endswith("</details>")
    assert "token has been revoked" in d  # the part the old 140-character cut lost
    assert "```" not in details(["p:m: [server] a ``` fence"]).split("```text\n", 1)[1].rsplit("\n```", 1)[0]


def test_model_label_and_one_line():
    assert model_label("cliproxy-claude:claude-opus-5-5") == "claude-opus-5-5 (cliproxy-claude)"
    assert model_label("odd") == "odd"
    line = one_line([PROXY_LINE, PROXY_LINE])
    assert line.startswith("claude-opus-5-5 (cliproxy-claude): ") and line.count("Connections") == 1


def test_the_texts_follow_the_language():
    i18n.set_language("tr")
    try:
        assert "Bağlantılar" in explain(PROXY_LINE.partition(": ")[2])
        assert reasons_text([PROXY_LINE]).startswith("Neden:") and "Teknik ayrıntılar" in details([PROXY_LINE])
    finally:
        i18n.set_language("en")


def test_the_halt_notice_is_readable_and_keeps_the_details(workdir, monkeypatch):
    agent, _, ui = make_agent(workdir)

    def fail(*a, **k):
        raise AllProvidersFailed("brain", [PROXY_LINE])

    monkeypatch.setattr(agent.router, "chat", fail)
    agent.run_turn("hi")
    notice = agent.messages[-1]
    assert notice.get("_error") and "Sign in again in Connections" in notice["content"]
    assert "token has been revoked" in notice["content"].split("<details>", 1)[1]  # whole, inside the folded block
    assert "(provide\n" not in notice["content"] and not notice["content"].rstrip().endswith("(provide")
    # the raw failure no longer also goes out as an info line (the phone showed it as a second, raw red note)
    assert not any("auth_unavailable" in i for i in ui.infos)


def test_the_notification_preview_drops_the_folded_details():
    text = "None of the next models could answer.\n\n" + reasons_text([PROXY_LINE]) + "\n\n" + details([PROXY_LINE])
    p = preview(text)
    assert "details" not in p.lower() and "auth_unavailable" not in p and "Sign in again" in p


def test_a_failed_summary_says_why_in_words(workdir):
    agent, _, ui = make_agent(workdir, compact_at_tokens=16000, compact_shared_cache=False)

    def fail(*a, **k):
        raise AllProvidersFailed("brain", [PROXY_LINE])

    agent.router.chat = fail
    for i in range(12):
        agent.messages += [{"role": "user", "content": f"request {i} " + "x" * 6000},
                           {"role": "assistant", "content": f"answer {i} " + "y" * 6000}]
    assert agent._maybe_compact() is False
    line = next(i for i in ui.infos if i.startswith("summarizing failed"))
    assert "Sign in again in Connections" in line and "{" not in line
