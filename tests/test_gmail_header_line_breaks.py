"""gmail: a subject or recipient list with line breaks makes a valid mail instead of a ValueError from EmailMessage."""

from __future__ import annotations

import base64
import email
from email import policy

import pytest

from alice.tools import gmail


def parsed(raw):
    return email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=policy.default)


def test_subject_with_line_breaks_becomes_one_line():
    m = parsed(gmail._raw("a@x.com", "Proje\nteslimi \r\n hakkında", "gövde"))
    assert m["Subject"] == "Proje teslimi hakkında"


@pytest.mark.parametrize("field", ["to", "cc"])
def test_recipients_on_separate_lines_become_a_list(field):
    kw = {"to": "a@x.com", "cc": ""}
    kw[field] = "a@x.com\nb@x.com\r\n"
    m = parsed(gmail._raw(kw["to"], "S", "b", cc=kw["cc"]))
    assert m[field.capitalize()] == "a@x.com, b@x.com"


def test_normal_headers_are_unchanged():
    m = parsed(gmail._raw("a@x.com, b@x.com", "Konu", "b", cc="c@x.com"))
    assert m["To"] == "a@x.com, b@x.com" and m["Cc"] == "c@x.com" and m["Subject"] == "Konu"
