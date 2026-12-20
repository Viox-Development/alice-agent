"""ZTE modem client: host forms, login answers, session timeouts, restart cut-offs, device lists; and imaging."""

from __future__ import annotations

import base64
import builtins
import io

import httpx
import pytest
from PIL import Image

from alice.home import zte
from alice.tools import imaging


class Modem:
    """A small ZTE web UI: answers by _tag, records every request."""

    def __init__(self, **answers):
        self.answers = answers
        self.reqs: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.reqs.append(req)
        params = dict(req.url.params)
        tag = "menuView" if params.get("_type") == "menuView" else params.get("_tag", "") or "/"
        key = f"{req.method} {tag}"
        ans = self.answers.get(key, self.answers.get(tag))
        if callable(ans):
            ans = ans(req)
        if isinstance(ans, BaseException):
            raise ans
        if isinstance(ans, httpx.Response):
            return ans
        if isinstance(ans, list):
            ans = ans.pop(0) if len(ans) > 1 else ans[0]
            if isinstance(ans, BaseException):
                raise ans
        return httpx.Response(200, text=ans if ans is not None else "")

    def tags(self):
        return [("menuView" if dict(r.url.params).get("_type") == "menuView" else dict(r.url.params).get("_tag", ""))
                for r in self.reqs]


LOGIN = {"GET login_entry": '{"lockingTime": "-1", "loginErrMsg": "", "sess_token": "S0"}',
         "login_token": "<ajax_response_xml_root>99</ajax_response_xml_root>",
         "POST login_entry": '{"sess_token": "S1"}'}


def client(modem: Modem, host: str = "192.168.1.1") -> zte.ZTE:
    return zte.ZTE(host, "admin", "pw", httpx.Client(transport=httpx.MockTransport(modem)))


@pytest.fixture(autouse=True)
def no_check_header(monkeypatch):
    monkeypatch.setattr(zte, "check_header", lambda body: None)


# ------------------------------------------------------------------------------- host
@pytest.mark.parametrize("host, base", [
    ("192.168.1.1", "http://192.168.1.1/"),
    (" 192.168.1.1/ ", "http://192.168.1.1/"),
    ("http://192.168.1.1/", "http://192.168.1.1/"),
    ("https://modem.lan", "https://modem.lan/"),
])
def test_host_written_as_an_address(host, base):
    # Before: "http://192.168.1.1/" became "http://http://192.168.1.1//", which httpx could not open.
    assert zte.ZTE(host, "", "pw", httpx.Client()).base == base


def test_host_with_scheme_reaches_the_modem():
    m = Modem(**LOGIN)
    client(m, "http://192.168.1.1").login()
    assert {r.url.host for r in m.reqs} == {"192.168.1.1"} and m.reqs[0].url.path == "/"


def test_missing_password_and_default_user():
    with pytest.raises(zte.ModemError, match="MODEM_PASSWORD"):
        zte.ZTE("h", "admin", "")
    assert zte.ZTE("h", "", "pw", httpx.Client()).user == "admin"


# ------------------------------------------------------------------------------- login answers
@pytest.mark.parametrize("answers, match", [
    ({"GET login_entry": "<html>"}, "login page is not"),
    ({"GET login_entry": "[1, 2]"}, "login page is not"),
    ({"GET login_entry": '{"sess_token": "S0"}', "login_token": "<html>no salt</html>"}, "login salt"),
    ({**LOGIN, "POST login_entry": '"ok"'}, "login answer is not"),
    ({**LOGIN, "POST login_entry": '{"loginErrMsg": "bad"}'}, "login refused \\(bad\\)"),
    ({"GET login_entry": '{"lockingTime": "30"}'}, "locked for 30 s"),
])
def test_login_answers_that_are_errors(answers, match):
    with pytest.raises(zte.ModemError, match=match):
        client(Modem(**answers)).login()


def test_login_keeps_the_first_token_when_the_answer_has_none():
    r = client(Modem(**{**LOGIN, "POST login_entry": "{}"}))
    r.login()
    assert r.token == "S0"


def test_login_body_carries_hash_user_and_token():
    m = Modem(**LOGIN)
    r = zte.ZTE("h", "ad min", "pw", httpx.Client(transport=httpx.MockTransport(m)))
    r.login()
    post = next(x for x in m.reqs if x.method == "POST").content.decode()
    assert "Username=ad%20min" in post and "_sessionTOKEN=S0" in post and "pw" not in post.split("Password=")[1][:5]
    assert r.token == "S1"


# ------------------------------------------------------------------------------- pages and sessions
def test_session_timeout_logs_in_again_and_reopens_the_menu():
    pages = ["<IF_ERRORSTR>SessionTimeout</IF_ERRORSTR>", "<Instance/>"]
    m = Modem(**LOGIN, **{"menuView": '_sessionTmpToken = "T9";',
                          "accessdev_landevs_lua.lua": pages})
    r = client(m)
    r.menu("localNetStatus")
    text = r._page("?_type=menuData&_tag=accessdev_landevs_lua.lua")
    assert text == "<Instance/>" and r.token == "T9" and r.menu_now == "localNetStatus"
    assert m.tags() == ["menuView", "accessdev_landevs_lua.lua", "login_entry", "login_token", "login_entry",
                        "menuView", "accessdev_landevs_lua.lua"]


def test_session_timeout_twice_is_an_error():
    m = Modem(**LOGIN, **{"x": "<IF_ERRORSTR>SessionTimeout</IF_ERRORSTR>"})
    with pytest.raises(zte.ModemError, match="could not open a modem session"):
        client(m)._page("?_type=menuData&_tag=x")


def test_query_needs_succ_and_keeps_the_post_token():
    m = Modem(**{"ok": "<IF_ERRORSTR>SUCC</IF_ERRORSTR><_sessionTmpTokenByPost>P7</_sessionTmpTokenByPost>",
                 "no": "<IF_ERRORSTR>FAIL</IF_ERRORSTR>"})
    r = client(m)
    r._page("?_tag=ok", query=True)
    assert r.post_token == "P7"
    with pytest.raises(zte.ModemError, match="refused the request"):
        r._page("?_tag=no", query=True)


def test_menu_is_opened_once_unless_forced():
    m = Modem(menuView="page")
    r = client(m)
    assert r.menu("a") == "page" and r.menu("a") == "" and r.menu("a", force=True) == "page"
    assert m.tags() == ["menuView", "menuView"]


def test_menu_page_without_token_keeps_the_old_one():
    r = client(Modem(menuView="no token here"))
    r.token = "OLD"
    r.menu("x")
    assert r.token == "OLD"


# ------------------------------------------------------------------------------- restart and logout
RESTART = {"menuView": "", "devmgr_statusmgr_lua.lua": "<IF_ERRORSTR>SUCC</IF_ERRORSTR>"
           "<_sessionTmpTokenByPost>P1</_sessionTmpTokenByPost>"}


def test_restart_posts_both_tokens():
    m = Modem(**RESTART, **{"devmgr_restartmgr_lua.lua": "<IF_ERRORSTR>SUCC</IF_ERRORSTR>"})
    r = client(m)
    r.token = "T"
    r.restart()
    body = m.reqs[-1].content.decode()
    assert "IF_ACTION=Restart" in body and "_sessionTOKEN=T" in body and "_sessionTOKENByPost=P1" in body


def test_restart_cut_off_by_the_modem_going_down_is_fine():
    m = Modem(**RESTART, **{"devmgr_restartmgr_lua.lua": httpx.ReadError("cut"), "/": httpx.ConnectError("down")})
    client(m).restart()
    assert m.reqs[-1].url.path == "/"


def test_restart_error_while_the_modem_still_answers_is_raised():
    m = Modem(**RESTART, **{"devmgr_restartmgr_lua.lua": "<IF_ERRORSTR>FAIL</IF_ERRORSTR>", "/": "up"})
    with pytest.raises(zte.ModemError, match="refused the request"):
        client(m).restart()


def test_logout_ignores_http_errors():
    m = Modem(logout_entry=httpx.Response(500))
    r = client(m)
    r.token = "T"
    r.logout()
    assert m.reqs[0].content.decode() == "IF_LogOff=1&_sessionTOKEN=T"
    r.close()


# ------------------------------------------------------------------------------- parsing
def test_tmp_token_plain_and_missing():
    assert zte.tmp_token('_sessionTmpToken = "abc123";') == "abc123"
    assert zte.tmp_token("nothing") is None


def test_instances_skip_broken_xml_and_empty_instances():
    assert zte.instances("<not xml") == []
    xml = ("<r><Instance><ParaName>A</ParaName><ParaValue> 1 </ParaValue><ParaName>B</ParaName></Instance>"
           "<Instance><Other/></Instance></r>")
    assert zte.instances(xml) == [{"A": "1"}]


def test_device_rows_merge_by_mac_and_wifi_wins():
    lan = ("<r><Instance><ParaName>MACAddress</ParaName><ParaValue>AA:BB</ParaValue>"
           "<ParaName>IPAddress</ParaName><ParaValue>10.0.0.2</ParaValue></Instance>"
           "<Instance><ParaName>IPAddress</ParaName><ParaValue>10.0.0.9</ParaValue></Instance></r>")
    wifi = ("<r><Instance><ParaName>macaddr</ParaName><ParaValue>aa:bb</ParaValue>"
            "<ParaName>HostName</ParaName><ParaValue>phone</ParaValue>"
            "<ParaName>ESSID</ParaName><ParaValue>Home</ParaValue></Instance>"
            "<Instance><ParaName>MAC</ParaName><ParaValue>CC</ParaValue></Instance></r>")
    assert zte.device_rows(lan, wifi) == [
        {"mac": "aa:bb", "ip": "10.0.0.2", "name": "phone", "link": "Wi-Fi (Home)"},
        {"mac": "cc", "ip": "", "name": "", "link": "Wi-Fi"},
    ]
    assert zte._pick({"x": ""}, "x", "y") == ""


def test_devices_reads_both_lists():
    item = "<r><Instance><ParaName>MAC</ParaName><ParaValue>{}</ParaValue></Instance></r>"
    m = Modem(menuView="", **{"accessdev_landevs_lua.lua": item.format("01"),
                              "accessdev_ssiddev_lua.lua": item.format("02")})
    rows = client(m).devices()
    assert [(r["mac"], r["link"]) for r in rows] == [("01", "kablo"), ("02", "Wi-Fi")]


def test_check_header_without_cryptography(monkeypatch):
    monkeypatch.undo()  # the real check_header
    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("cryptography"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    assert zte.check_header("a=1") is None


def test_check_header_is_encrypted_digest(monkeypatch):
    pytest.importorskip("cryptography")
    monkeypatch.undo()  # the real check_header
    out = zte.check_header("a=1")
    assert out and len(base64.b64decode(out)) == 256


def test_check_header_goes_on_posts_only(monkeypatch):
    monkeypatch.setattr(zte, "check_header", lambda body: "SIG")
    m = Modem(x="ok")
    r = client(m)
    r._req("?_tag=x")
    r._req("?_tag=x", "a=1")
    assert "check" not in m.reqs[0].headers and m.reqs[1].headers["check"] == "SIG"
    assert m.reqs[1].headers["content-type"] == "application/x-www-form-urlencoded"


# ------------------------------------------------------------------------------- imaging
def _decode(b64: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(b64)))


def test_thin_strip_keeps_one_row():
    # Before: 10000x3 at 1000 wide rounded to 0 rows and PIL raised "height and width must be > 0".
    out, scale = imaging.image_to_png_b64(Image.new("RGB", (10000, 3)), 1000)
    assert scale == 10.0 and _decode(out).size == (1000, 1)


def test_small_image_is_not_resized_and_odd_modes_become_rgb():
    out, scale = imaging.image_to_png_b64(Image.new("L", (40, 20)), 100)
    img = _decode(out)
    assert scale == 1.0 and img.size == (40, 20) and img.mode == "RGB"
    out, _ = imaging.image_to_png_b64(Image.new("RGBA", (300, 100)), 150)
    assert _decode(out).size == (150, 50) and _decode(out).mode == "RGBA"


def test_file_to_png_b64(tmp_path):
    p = tmp_path / "a.jpg"
    Image.new("RGB", (64, 32), "red").save(p)
    assert _decode(imaging.file_to_png_b64(p, 32)).size == (32, 16)


def test_screen_capture_picks_the_new_or_old_mss(monkeypatch):
    import sys
    import types

    new = types.SimpleNamespace(MSS=lambda: "new")
    monkeypatch.setitem(sys.modules, "mss", new)
    assert imaging.screen_capture()._inner == "new"  # wrapped by the privacy guard (#1380)
    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(mss=lambda: "old"))
    assert imaging.screen_capture()._inner == "old"
