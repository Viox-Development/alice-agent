"""The workflow schema checker (alice/workflow/schema.py) at its edges: "$" anywhere in a pattern is the very end, as
in ECMA patterns; values that are not JSON; patterns that can't be checked; and schemas that are wrong themselves."""

from __future__ import annotations

import math
import re
import sys
import warnings

import pytest

from alice.workflow import schema as sc
from alice.workflow.schema import _cost, _matches, _python, check, schema_problems


# ------------------------------------------------------------------------------------------------ "$" is the end
@pytest.mark.parametrize("pattern, python", [
    ("a$", r"a\Z"),
    (r"a\$", r"a\$"),  # an escaped dollar is a dollar sign
    (r"a\\$", r"a\\\Z"),  # an escaped backslash, then the end
    ("^a$|^b$", r"^a\Z|^b\Z"),  # every anchor, not only the last character
    ("(yes$)", r"(yes\Z)"),
    ("[$]x$", r"[$]x\Z"),  # a dollar in a class is a character
    ("[]$]$", r"[]$]\Z"),  # "]" first in a class is a character, so the class goes on
    ("[^]$]", "[^]$]"),
    (r"[\]$]", r"[\]$]"),
    ("x\\", "x\\"),  # a lone backslash at the end is left for the compiler to refuse
])
def test_every_dollar_anchor_becomes_the_very_end(pattern, python):
    assert _python(pattern) == python


@pytest.mark.parametrize("pattern", ["^a$|^b$", "^(a$|b$)", "^(?:yes$|no$)"])
def test_a_final_newline_does_not_slip_past_a_dollar_inside_the_pattern(pattern):
    # Python's "$" also matches before a final newline; only a "$" at the very end of the pattern was rewritten.
    schema = {"type": "string", "pattern": pattern}
    assert check(schema, "a" if "a" in pattern else "yes") == []
    assert check(schema, ("a" if "a" in pattern else "yes") + "\n")


def test_a_dollar_sign_in_a_class_still_matches_a_dollar():
    assert check({"type": "string", "pattern": "^[$]\\d+$"}, "$12") == []
    assert check({"type": "string", "pattern": "^[$]\\d+$"}, "€12")


# ------------------------------------------------------------------------------------------------ values
def test_values_that_are_not_json():
    assert check({"type": "array"}, (1, 2)) == ["the answer: must be array, got tuple [1, 2]"]
    got = check({"type": "string"}, {1, 2})
    assert got == ["the answer: must be string, got set {1, 2}"]  # a set is no JSON: shown as Python writes it


def test_exclusive_maximum():
    assert check({"type": "number", "exclusiveMaximum": 5}, 5) == ["the answer: must be less than 5, got 5"]
    assert check({"type": "number", "exclusiveMaximum": 5}, 4.5) == []


def test_a_value_too_deep_to_compare_is_a_problem_not_a_crash():
    deep: list = []
    for _ in range(sys.getrecursionlimit() * 2):
        deep = [deep]
    assert check({"enum": [deep]}, deep) == ["the answer is nested too deeply"]


# ------------------------------------------------------------------------------------------------ patterns
def test_an_invalid_pattern_has_no_answer():
    assert _matches("(", "x") is None
    assert check({"type": "string", "pattern": "("}, "x") == ["the answer: the pattern ( takes too long to check"]


def test_a_pattern_with_very_many_choices_costs_infinitely_much():
    assert _cost("a?" * 400, 1000) == math.inf  # the power overflows a float
    assert _matches("^" + "a?" * 400 + "$", "aaa") is True  # checked in its own process, still answered


def test_cost_on_a_python_without_re_parser(monkeypatch):
    pytest.importorskip("sre_parse")
    if hasattr(re, "_parser"):  # Python 3.11+: hide re._parser so the sre_parse fallback runs
        monkeypatch.delattr(re, "_parser")
        monkeypatch.setitem(sys.modules, "re._parser", None)
    # On 3.10 re is a plain module with no _parser, so the import already fails. A None in sys.modules there would
    # be handed back by "from re import _parser" as the module itself (the from-import falls back to sys.modules).
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        assert 0 < _cost("abc", 10) < 1e6  # Python 3.10 has only sre_parse
        assert _cost("(a+)+", 10) == math.inf


# ------------------------------------------------------------------------------------------------ the schema itself
def _deep_schema(levels: int) -> dict:
    inner: dict = {"type": "string"}
    for _ in range(levels):
        inner = {"type": "object", "properties": {"x": inner}}
    return inner


@pytest.mark.parametrize("schema, problem", [
    (_deep_schema(sc.MAX_DEPTH + 2), "nested too deeply"),
    ({"type": "object", "properties": ["a", "b"]}, "schema.properties: must be a dict"),
    ({"type": "object", "required": "a"}, "schema.required: must be a list of names"),
    ({"type": "object", "required": [1]}, "schema.required: must be a list of names"),
    ({"type": "object", "properties": {"a": {"enum": "abc"}}}, "schema.properties.a.enum: must be a list"),
    ({"type": "object", "properties": {"a": {"anyOf": []}}}, "schema.properties.a.anyOf: must be a list"),
    ({"type": "object", "properties": {"a": {"oneOf": [{"type": "text"}]}}}, "schema.properties.a.oneOf[0].type: unknown"),
    ({"type": "object", "properties": {"a": {"type": "array", "maxItems": "3"}}}, "maxItems: must be a number"),
    ({"type": "object", "properties": {"a": {"type": "integer", "minimum": True}}}, "minimum: must be a number"),
    ({"type": "object", "properties": {"a": {"pattern": "x" * 1001}}}, "pattern: must be a text of at most 1000"),
    ({"type": "object", "properties": {"a": {"pattern": 5}}}, "pattern: must be a text of at most 1000"),
])
def test_schema_problems(schema, problem):
    got = schema_problems(schema)
    assert any(problem in p for p in got), got


def test_good_nested_forms_pass():
    schema = {"type": "object", "properties": {"a": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                                               "b": {"allOf": [{"type": "integer"}, {"minimum": 0}]}}}
    assert schema_problems(schema) == []
