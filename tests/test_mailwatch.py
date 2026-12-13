from __future__ import annotations

import json
from types import SimpleNamespace


class Router:
    def __init__(self, answers):
        self.answers = answers
        self.calls = 0

    def chat(self, role, msgs, **k):
        self.calls += 1
        content = msgs[0]["content"]
        for key, ans in self.answers.items():
            if key in content:
                return SimpleNamespace(message={"content": json.dumps(ans)})
        return SimpleNamespace(message={"content": '{"kind": "none"}'})


