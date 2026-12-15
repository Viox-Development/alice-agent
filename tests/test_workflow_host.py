"""The workflow host (alice/workflow/host.py) driven in this process: compiling, fixed set order, the names a script
can reach, serialising results and the scheduler. test_workflow_engine.py runs it as a real child process; doing it
here as well lets these paths be checked one by one and counted by coverage."""

from __future__ import annotations

import io
import json

import pytest

from alice.workflow import host
from alice.workflow.host import FrozenSet, Host, Set, WorkflowError, _depth, _dumps, _fix, build


def run(source: str, replies=(), args=None, budget=None, ack=False, spent=0) -> list[dict]:
    """Run a script to the end. Engine replies are queued up front: the host reads them one at a time and only when it
    has nothing else to do, so the order is the same as if they came later."""
    out = io.BytesIO()
    h = Host(out)
    h.inbox.put({"budget": budget, "spent": spent, "ack": ack, "source": source, "name": "t", "args": args or {}})
    for r in replies:
        h.inbox.put(r)
    h.run()
    return [json.loads(line) for line in out.getvalue().splitlines()]


def result(source: str, **kw) -> dict:
    return run(source, **kw)[-1]


def done(source: str, **kw):
    last = result(source, **kw)
    assert last["t"] == "done", last
    return last["value"]


def failed(source: str, **kw) -> str:
    last = result(source, **kw)
    assert last["t"] == "failed", last
    return last["error"]


def reply(call: int, value=None, spent=0, error=None) -> dict:
    return {"t": "agent", "id": call, "value": value, "spent": spent, "error": error}


# Compiling ------------------------------------------------------------------------------------------------------

def compiled(source: str):
    space = {"__builtins__": dict(host.BUILTINS), "_wf_set": Set, "_wf_fix": _fix}
    exec(build(source, "<test>"), space)
    return space["_wf_main"]


def call_main(source: str, **api):
    names = dict.fromkeys(host.API)
    names.update(api)
    coro = compiled(source)(*(names[n] for n in host.API))
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value
    raise AssertionError("the script awaited something")


def test_build_defines_main_with_the_api_as_parameters():
    import inspect

    main = compiled("return args")
    assert inspect.iscoroutinefunction(main) and list(inspect.signature(main).parameters) == list(host.API)
    assert call_main("args = args or {'d': 1}\nreturn args") == {"d": 1}  # not an unbound local
    assert call_main("") is None  # an empty script still builds


def test_build_reports_syntax_errors_with_the_filename():
    with pytest.raises(SyntaxError) as e:
        build("x = (", "<workflow>")
    assert e.value.filename == "<workflow>"


@pytest.mark.parametrize("expr", [
    "{'b', 'a', 'c', 'aa'}",
    "{x for x in ['q', 'w', 'e', 'r']}",
    "set(['q', 'w']) | {'e', 'r'}",
    "{'q', 'w', 'e'} & {'w', 'e', 'z'}",
    "{'q', 'w', 'e'} - {'w'}",
    "{'q', 'w'} ^ {'w', 'e'}",
    "{'k1': 1, 'k2': 2}.keys() | {'k3'}",
    "{'k1': 1, 'k2': 2}.keys() - {'k1'}",
    "set('alice').union('bob').difference('x')",
    "frozenset({'z', 'y'}) | frozenset({'x'})",
])
def test_sets_come_out_in_a_fixed_order(expr):
    got = call_main(f"s = {expr}\nreturn [list(s), [v for v in s], sorted(s) == list(s)]")
    assert got[0] == got[1] and got[2]


def test_mixed_types_order_by_type_then_repr_and_pop_takes_the_first():
    assert call_main("return list({3, 'a', 1, 'b', (1,)})") == [1, 3, "a", "b", (1,)]
    assert call_main("s = {'c', 'a', 'b'}\nfirst = s.pop()\nreturn [first, list(s)]") == ["a", ["b", "c"]]
    with pytest.raises(KeyError, match="empty set"):
        call_main("s = set()\nreturn s.pop()")


def test_set_methods_keep_the_fixed_order_type():
    s = Set({"b", "a"})
    for out in (s.union({"c"}), s | {"c"}, {"c"} | s, s.copy(), s - {"a"}, {"a", "z"} - s, s ^ {"z"}, s & {"a"}):
        assert type(out) is Set
    assert type(FrozenSet({"x"}) | {"y"}) is FrozenSet
    assert s.__or__(5) is NotImplemented  # an unsupported operand is passed on, not wrapped


def test_non_set_binops_are_left_alone():
    assert call_main("return [7 - 2, 6 & 3, 4 | 1, 5 ^ 1, 'a' + 'b']") == [5, 2, 5, 4, "ab"]


def test_functions_made_in_a_loop_keep_that_iterations_values():
    src = """
fs = []
for f in ['a', 'b', 'c']:
    tag = f.upper()
    fs.append(lambda: f + tag)
    def named(x=1):
        return f * x
    fs.append(named)
return [g() for g in fs]
"""
    assert call_main(src) == ["aA", "a", "bB", "b", "cC", "c"]


def test_loop_value_set_after_the_function_is_not_frozen():
    src = """
fs = []
i = 0
while i < 3:
    fs.append(lambda: late)
    late = i
    i += 1
return [g() for g in fs]
"""
    assert call_main(src) == [2, 2, 2]  # late is set after the lambda in the loop body: ordinary late binding


def test_comprehension_lambdas_and_their_own_parameters():
    assert call_main("return [g() for g in [lambda: x * 2 for x in range(3)]]") == [0, 2, 4]
    assert call_main("return [g(10) for g in [lambda x: x + 1 for x in range(3)]]") == [11, 11, 11]
    assert call_main("return [g() for g in [lambda x=5: x for x in range(2)]]") == [5, 5]


def test_names_deleted_in_the_loop_are_not_frozen():
    src = """
out = []
for n in [1, 2]:
    tmp = n
    del tmp
    out.append(lambda: n)
return [g() for g in out]
"""
    assert call_main(src) == [1, 2]


def test_nested_blocks_inside_a_loop():
    src = """
fs = []
for n in range(3):
    if n >= 0:
        extra = n * 10
        fs.append(lambda: (n, extra))  # inside the if block, after extra is set there
return [g() for g in fs]
"""
    assert call_main(src) == [(0, 0), (1, 10), (2, 20)]



# #591: a name that every way through a compound statement sets counts as set after it.
def test_name_set_in_both_branches_of_if_else_is_kept():
    src = """
fs = []
for n in range(3):
    if n % 2:
        p = f"odd {n}"
    elif n == 2:
        p = f"two {n}"
    else:
        p = f"even {n}"
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == ["even 0", "odd 1", "two 2"]


def test_name_set_only_in_one_branch_is_left_alone():
    # p might be unset when the lambda is made (n == 0): it must not become a keyword default, which would raise
    # NameError right there. Late binding then gives the last value, as plain Python would.
    src = """
fs = []
for n in range(3):
    if n:
        p = n
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == [2, 2, 2]
    src_no_else = """
fs = []
for n in range(2):
    p = -1
    if n:
        q = n
    else:
        pass
    fs.append(lambda: (p, q))
return [g()[0] for g in fs[1:]]
"""
    assert call_main(src_no_else) == [-1]


def test_branch_that_leaves_the_loop_body_does_not_count_against_the_name():
    src = """
fs = []
for n in range(4):
    if n % 2:
        p = n
    else:
        continue
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == [1, 3]


def test_name_set_in_try_body_or_finally_is_kept():
    src = """
fs = []
for n in range(3):
    try:
        p = n * 2
    finally:
        q = n * 3
    fs.append(lambda: (p, q))
return [g() for g in fs]
"""
    assert call_main(src) == [(0, 0), (2, 3), (4, 6)]
    with_handlers = """
fs = []
for n in range(3):
    try:
        p = 10 // n
    except ZeroDivisionError:
        p = -1
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(with_handlers) == [-1, 10, 5]
    handler_skips_it = """
fs = []
for n in range(3):
    try:
        p = 10 // n
    except ZeroDivisionError:
        pass
    fs.append(lambda: p)
return [g() for g in fs[1:]]
"""
    assert call_main(handler_skips_it) == [5, 5]  # left alone: p may be unset after the handler


def test_name_set_in_with_body_is_kept():
    class Ctx:
        def __enter__(self):
            return "ctx"

        def __exit__(self, *exc):
            return False

    src = """
fs = []
for n in range(3):
    with args as c:
        p = f"{c} {n}"
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src, args=Ctx()) == ["ctx 0", "ctx 1", "ctx 2"]


def test_name_set_in_every_case_of_a_match_with_a_wildcard_is_kept():
    src = """
fs = []
for n in range(3):
    match n:
        case 0:
            p = "zero"
        case 1:
            p = "one"
        case _:
            p = "many"
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == ["zero", "one", "many"]
    no_wildcard = """
fs = []
for n in range(3):
    match n:
        case 0:
            p = "zero"
        case _ if n > 5:
            p = "big"
    fs.append(lambda: p)
return [g() for g in fs[:1]]
"""
    assert call_main(no_wildcard) == ["zero"]  # left alone: n == 1 and 2 match no case


def test_ways_through_that_never_fall_through_are_skipped_at_any_depth():
    src = """
fs = []
for n in range(4):
    if n % 2:
        p = n
    else:
        if n == 0:
            continue
        else:
            continue
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == [1, 3]
    finally_raises = """
fs = []
for n in range(3):
    if n == 99:
        try:
            p = n
        finally:
            raise ValueError("never")
    else:
        p = -n
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(finally_raises) == [0, -1, -2]


def test_a_capture_case_counts_as_the_wildcard():
    src = """
fs = []
for n in range(3):
    match n:
        case 0:
            p = "zero"
        case (other as same):
            p = f"n{same}"
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == ["zero", "n1", "n2"]

def test_name_deleted_in_one_branch_never_counts():
    src = """
fs = []
for n in range(2):
    p = n
    if n:
        p = 5
    else:
        p = 6
        del p
        p = 7
    fs.append(lambda: p)
return [g() for g in fs]
"""
    assert call_main(src) == [5, 5]

# Names a script can reach ---------------------------------------------------------------------------------------

def test_names_only_expose_their_functions():
    assert host.JSON.loads('{"a": 1}') == {"a": 1}
    assert host.RE.IGNORECASE == int(host.re.IGNORECASE)
    with pytest.raises(AttributeError, match="not available in workflow scripts"):
        host.JSON.JSONDecoder  # noqa: B018
    with pytest.raises(AttributeError, match="not available"):
        host.RE.__class__.__getattr__(host.RE, "sre_compile")
    with pytest.raises(AttributeError, match="read-only"):
        host.JSON.dumps = print


@pytest.mark.parametrize("expr,error", [
    ("json.JSONDecoder", "not available in workflow scripts"),
    ("re.compile_all", "not available in workflow scripts"),
    ("open('x')", "NameError"),
    ("__import__('os')", "NameError"),
    ("eval('1')", "NameError"),
    ("getattr(json, 'x')", "NameError"),
])
def test_scripts_cannot_reach_around_the_api(expr, error):
    err = failed(f"return {expr}")
    assert error in err


def test_underscore_attributes_are_refused_before_the_host_runs_them():
    """_Names keeps its table in a slot, which plain attribute lookup finds: the host relies on script.py refusing
    underscore names, so check that this layer really is there."""
    from alice.workflow.script import ScriptError, parse

    for code in ("return json._names", "return re.__class__", "x = budget._host"):
        with pytest.raises(ScriptError, match="underscore"):
            parse('META = {"name": "t", "description": "d"}\n' + code)


def test_import_fails_without_running_anything():
    err = failed("import os\nreturn os.getcwd()")
    assert "ImportError" in err and "__import__" in err


def test_script_print_goes_to_the_log():
    msgs = run("print('a', 1, sep='-')\nreturn 0")
    assert {"t": "log", "text": "a-1"} in msgs


# Serialising ----------------------------------------------------------------------------------------------------

def test_dumps_sets_default_and_errors():
    assert json.loads(_dumps({"s": Set({"b", "a"})})) == {"s": ["a", "b"]}
    assert _dumps(object(), default=lambda v: "custom") == '"custom"'
    with pytest.raises(TypeError, match="object is not JSON data"):
        _dumps(object())
    assert _dumps({"ü": 1}) == '{"ü": 1}'  # ensure_ascii is off by default


def test_fix_only_wraps_plain_sets():
    assert type(_fix({1})) is Set
    fs = frozenset({1})
    assert _fix(fs) is fs and _fix([1]) == [1]


def test_depth():
    assert _depth(1) == 1 and _depth([]) == 1 and _depth({"a": [1]}) == 3  # scalars count as a level
    deep: list = []
    cur = deep
    for _ in range(10):
        cur.append([])
        cur = cur[0]
    assert _depth(deep) == 11


def test_results_are_checked_before_they_leave():
    assert done("return {'s': {'b', 'a'}, 'f': frozenset({2, 1})}") == {"s": ["a", "b"], "f": [1, 2]}
    assert "must return JSON data, not range" in failed("return range(3)")
    assert "not awaited" in failed("return agent('x')")
    assert f"more than {host.MAX_DEPTH} levels" in failed(
        f"v = []\nfor _ in range({host.MAX_DEPTH + 5}):\n    v = [v]\nreturn v")


def test_returned_data_too_large(monkeypatch):
    monkeypatch.setattr(host, "MAX_LINE", 200)
    assert "the returned data is too large" in failed("return 'x' * 500")


# Scheduler ------------------------------------------------------------------------------------------------------

def test_agent_calls_go_out_in_order_and_results_come_back():
    msgs = run("a = agent('one', label='L')\nb = agent('two')\nreturn [await b, await a]",
               replies=[reply(2, "B", 5), reply(1, "A", 9)])
    sent = [m for m in msgs if m["t"] == "agent"]
    assert [(m["id"], m["prompt"]) for m in sent] == [(1, "one"), (2, "two")]
    assert sent[0]["opts"] == {"label": "L"} and sent[1]["opts"] == {}
    assert msgs[-1] == {"t": "done", "value": ["B", "A"]}


def test_refused_agent_call_raises_workflow_error_in_the_script():
    src = "try:\n    await agent('x')\nexcept RuntimeError as e:\n    return 'refused: ' + str(e)"
    assert done(src, replies=[reply(1, error="agent limit reached")]) == "refused: agent limit reached"


@pytest.mark.parametrize("call,error", [
    ("agent('')", "needs a prompt"),
    ("agent(3)", "needs a prompt"),
    ("agent('x', label=3)", "label must be a string"),
    ("agent('x', schema='s')", "schema must be a dict"),
    ("parallel([1])", "parallel() takes a list of functions"),
    ("parallel([lambda: 1] * (host_max + 1))", "at most"),
    ("pipeline([1], 5)", "stages must be functions"),
    ("pipeline([1], lambda a, b, c, d: 1)", "takes (prev)"),
    ("workflow('')", "needs the name"),
])
def test_api_argument_errors(call, error):
    err = failed(f"host_max = {host.MAX_ITEMS}\nreturn {call}")
    assert error in err


def test_prompt_too_long(monkeypatch):
    monkeypatch.setattr(host, "MAX_PROMPT", 10)
    assert "too long" in failed("return agent('x' * 11)")


def test_call_limit(monkeypatch):
    monkeypatch.setattr(host, "MAX_CALLS", 2)
    assert "more than 2 calls" in failed("for i in range(3):\n    agent('x')")


def test_parallel_items_fail_alone():
    msgs = run("""
async def own():
    return 'own'
def boom():
    raise ValueError('bad item')
return await parallel([lambda: agent('a'), boom, own(), lambda: 7])
""", replies=[reply(1, "A")])
    assert msgs[-1] == {"t": "done", "value": ["A", None, "own", 7]}
    assert any(m["t"] == "log" and "parallel() item 2 failed: ValueError: bad item" in m["text"] for m in msgs)


def test_pipeline_stage_arguments():
    src = """
return await pipeline(['a', 'b'],
    lambda prev: prev.upper(),
    lambda prev, item: prev + item,
    lambda prev, item, i: f'{prev}{i}',
    lambda *xs: len(xs),
    str,
    lambda prev, k='kept': prev + k)
"""
    assert done(src) == ["3kept", "3kept"]


def test_pipeline_awaits_agent_stages():
    assert done("return await pipeline(['x'], lambda p: agent(p), lambda p: p + '!')",
               replies=[reply(1, "X")]) == ["X!"]


def test_awaiting_something_else_is_refused():
    """Scripts cannot define classes, so only a coroutine driven from outside can yield a foreign object."""
    class Foreign:
        def __await__(self):
            yield "not a future"

    async def script():
        return await Foreign()

    h = Host(io.BytesIO())
    task = host._Task(h, script(), "t")
    h.ready.popleft()._step()
    assert task._done and "can be awaited" in str(task._error)
    assert repr(host._Future(h, "agent() call 1")) == "<agent() call 1: not awaited>"


def test_a_script_that_waits_on_itself_is_stopped():
    src = """
holder = [None]
async def item():
    return await holder[0]
t = parallel([item])
holder[0] = t
return await t
"""
    assert failed(src) == "the script waits for something that can never finish"


def test_unawaited_call_does_not_block_the_result():
    assert done("f = agent('x')\nreturn 1") == 1


def test_ack_sends_idle_with_the_number_of_results_seen():
    msgs = run("return [await agent('a'), await agent('b')]", replies=[reply(1, 1), reply(2, 2)], ack=True)
    assert [m for m in msgs if m["t"] == "idle"] == [{"t": "idle", "seen": 0}, {"t": "idle", "seen": 1}]


def test_budget_reports_spent_and_remaining():
    src = "a = budget.total\nb = budget.remaining()\nawait agent('x')\nreturn [a, b, budget.spent(), budget.remaining()]"
    assert done(src, budget=100, spent=10, replies=[reply(1, "", spent=130)]) == [100, 90, 130, 0]
    assert done("return budget.remaining() > 10 ** 9", budget=None) is True


def test_phase_and_log_notes_are_capped(monkeypatch):
    monkeypatch.setattr(host, "MAX_LOGS", 3)
    msgs = run("phase('A')\nphase('A')\nphase('B')\nfor i in range(10):\n    log(i)\nreturn 0")
    assert [m for m in msgs if m["t"] == "phase"] == [{"t": "phase", "title": "A"}, {"t": "phase", "title": "B"}]
    assert len([m for m in msgs if m["t"] == "log"]) == 1


def test_agent_carries_the_current_phase():
    msgs = run("phase('Read')\nreturn await agent('x')", replies=[reply(1, "ok")])
    assert next(m for m in msgs if m["t"] == "agent")["at"] == "Read"


def test_errors_name_the_script_line():
    err = failed("x = 1\ny = {}\nreturn y['missing']")
    assert err.startswith("KeyError: 'missing'") and "(line 3: return y['missing'])" in err


def test_memory_error_is_described_plainly():
    h = Host(io.BytesIO())
    assert "more than 1024 MB" in h.describe(MemoryError())
    assert h.describe(ValueError()) == "ValueError"


def test_startup_errors_are_reported():
    assert "SyntaxError" in failed("x = (")


def test_nested_workflow_runs_and_held_messages_are_kept():
    child = "phase('child')\nreturn [args, await agent('in child')]"
    replies = [{"t": "workflow", "name": "kid", "source": child, "error": None},
               reply(2, "C")]
    msgs = run("w = workflow('kid', {'n': 1})\nreturn await w", replies=replies)
    assert msgs[-1] == {"t": "done", "value": [{"n": 1}, "C"]}
    sent = [m for m in msgs if m["t"] in ("workflow", "agent")]
    assert sent[0] == {"t": "workflow", "id": 1, "name": "kid"} and sent[1]["prompt"] == "in child"


def test_reply_that_arrives_while_waiting_for_a_workflow_is_held():
    src = "a = agent('first')\nw = workflow('kid')\nreturn [await a, await w]"
    replies = [reply(1, "A"),  # comes before the workflow's source: held, handled later
               {"t": "workflow", "name": "kid", "source": "return 'K'", "error": None}]
    assert done(src, replies=replies) == ["A", "K"]


def test_nested_workflow_errors():
    assert "WorkflowError: no workflow named" in failed(
        "return await workflow('nope')", replies=[{"t": "workflow", "name": "nope", "source": "", "error":
                                                   "no workflow named 'nope'"}])
    inner = "return await workflow('again')"
    err = failed("return await workflow('kid')",
                 replies=[{"t": "workflow", "name": "kid", "source": inner, "error": None}])
    assert "one level only" in err and "workflow kid, line 1" in err


def test_finished_main_task_ignores_what_is_still_running():
    assert done("parallel([lambda: agent('never answered')])\nreturn 'early'") == "early"


def test_limit_is_best_effort(monkeypatch):
    import sys
    import types

    calls = []
    fake = types.SimpleNamespace(RLIMIT_AS=1, RLIMIT_CORE=2, RLIMIT_FSIZE=3,
                                 setrlimit=lambda which, v: calls.append(which) if which != 3 else (_ for _ in ()).throw(
                                     ValueError("not allowed")))
    monkeypatch.setitem(sys.modules, "resource", fake)
    host._limit()  # RLIMIT_NPROC missing, FSIZE refused: neither stops it
    assert calls == [1, 2]
    monkeypatch.setitem(sys.modules, "resource", None)
    host._limit()  # Windows: no resource module


def test_workflow_error_is_a_runtime_error():
    assert issubclass(WorkflowError, RuntimeError)


def test_a_task_handed_a_future_that_is_already_settled_runs_again_at_once():
    """`await` never yields a settled future, but a foreign awaitable can: the task must not wait on it forever."""
    h = Host(io.BytesIO())
    settled = host._Future(h, "agent() call 1")
    settled._settle("ready")

    class Foreign:
        def __await__(self):
            yield settled
            return "after"

    async def script():
        return await Foreign()

    task = host._Task(h, script(), "t")
    h.ready.popleft()._step()
    assert list(h.ready) == [task] and not task._done
    h.ready.popleft()._step()
    assert task._done and task._value == "after"
