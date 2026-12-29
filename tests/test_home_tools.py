"""The home tools (pc, wifi, android, tv): every action branch, error mapping and saved-address paths.

The device modules (alice.home.*) are replaced with fakes, so no command, network call or config write happens.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from alice import config as config_mod
from alice.home import android, modem, net, pc, samsung, wifi, zte
from alice.tools import extras
from alice.tools.base import COMPUTER, DANGER, READ, ToolContext, ToolError
from alice.tools.home import PC, TOOLS, Android, SamsungTV, Wifi


@pytest.fixture
def saved(monkeypatch):
    """Config writes land in a list instead of the user's config file."""
    rows: list[tuple[str, str, object]] = []
    monkeypatch.setattr(config_mod, "set_config_value", lambda s, k, v: rows.append((s, k, v)) or Path("x"))
    return rows


def _ctx(tmp_path, **sections) -> ToolContext:
    return ToolContext(cwd=Path(tmp_path), config=SimpleNamespace(data=dict(sections)))


def test_tools_list_has_the_four_home_tools():
    assert [t.name for t in TOOLS] == ["pc", "wifi", "android", "tv"]


# ---------- pc ----------

@pytest.mark.parametrize("args, risk", [
    ({"action": "restart"}, DANGER), ({"action": "sleep"}, DANGER), ({"action": "hibernate"}, DANGER),
    ({"action": "plans"}, READ), ({"action": "wol_info"}, READ), ({"action": "brightness"}, READ),
    ({"action": "brightness", "level": 40}, COMPUTER), ({"action": "lock"}, COMPUTER),
])
def test_pc_risk(args, risk):
    assert PC().risk_for(args) == risk


def test_pc_actions_call_the_matching_helper(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(pc, "lock", lambda: calls.append("lock") or "locked")
    monkeypatch.setattr(pc, "monitor_off", lambda: calls.append("off") or "screen off")
    monkeypatch.setattr(pc, "suspend", lambda hib: calls.append(("suspend", hib)) or "zz")
    monkeypatch.setattr(pc, "restart_in", lambda m: calls.append(("restart", m)) or "restarting")
    monkeypatch.setattr(pc, "set_plan", lambda p: calls.append(("plan", p)) or "plan set")
    monkeypatch.setattr(pc, "brightness", lambda lv, mon: calls.append(("bright", lv, mon)) or "50")
    monkeypatch.setattr(pc, "wol_info", lambda: "aa:bb")
    ctx = _ctx(tmp_path)
    t = PC()
    assert t.run(ctx, "lock").text == "locked"
    assert t.run(ctx, "monitor_off").text == "screen off"
    t.run(ctx, "sleep")
    t.run(ctx, "hibernate")
    t.run(ctx, "restart", minutes=5)
    assert t.run(ctx, "set_plan", plan="saver").text == "plan set"
    t.run(ctx, "brightness", level=30, monitor=2)
    assert t.run(ctx, "wol_info").text == "aa:bb"
    assert calls == ["lock", "off", ("suspend", False), ("suspend", True), ("restart", 5), ("plan", "saver"),
                     ("bright", 30, 2)]


def test_pc_plans_marks_the_active_one_and_handles_none(monkeypatch, tmp_path):
    monkeypatch.setattr(pc, "plans", lambda: [{"name": "Balanced", "active": True}, {"name": "Saver", "active": False}])
    assert PC().run(_ctx(tmp_path), "plans").text == "* Balanced\n  Saver"
    monkeypatch.setattr(pc, "plans", lambda: [])
    assert PC().run(_ctx(tmp_path), "plans").text == "power plan not found"


def test_pc_set_plan_needs_a_plan(tmp_path):
    with pytest.raises(ToolError, match="plan is required"):
        PC().run(_ctx(tmp_path), "set_plan")


@pytest.mark.parametrize("err", [RuntimeError("no ddc"), OSError("denied")])
def test_pc_helper_errors_become_tool_errors(monkeypatch, tmp_path, err):
    def boom():
        raise err
    monkeypatch.setattr(pc, "lock", boom)
    with pytest.raises(ToolError, match=str(err)):
        PC().run(_ctx(tmp_path), "lock")


def test_pc_unknown_action(tmp_path):
    with pytest.raises(ToolError, match="unknown action: dance"):
        PC().run(_ctx(tmp_path), "dance")


# ---------- wifi ----------

@pytest.mark.parametrize("action, risk", [
    ("modem_restart", DANGER), ("connect", COMPUTER), ("disconnect", COMPUTER), ("radio_on", COMPUTER),
    ("radio_off", COMPUTER), ("wake", COMPUTER), ("status", READ), ("scan", READ), ("devices", READ),
])
def test_wifi_risk(action, risk):
    assert Wifi().risk_for({"action": action}) == risk


def test_wifi_simple_actions(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(modem, "info", lambda: "ZTE H298A, up 3 days")
    monkeypatch.setattr(wifi, "status", lambda: "connected: Home")
    monkeypatch.setattr(wifi, "connect", lambda s, p: calls.append(("connect", s, p)) or f"connected to {s}")
    monkeypatch.setattr(wifi, "disconnect", lambda: "disconnected")
    monkeypatch.setattr(wifi, "radio", lambda on: calls.append(("radio", on)) or ("on" if on else "off"))
    ctx = _ctx(tmp_path)
    t = Wifi()
    assert t.run(ctx, "modem").text == "ZTE H298A, up 3 days"
    assert t.run(ctx, "status").text == "connected: Home"
    assert t.run(ctx, "connect", ssid="Home", password="pw").text == "connected to Home"
    assert t.run(ctx, "disconnect").text == "disconnected"
    assert t.run(ctx, "radio_on").text == "on"
    assert t.run(ctx, "radio_off").text == "off"
    assert calls == [("connect", "Home", "pw"), ("radio", True), ("radio", False)]


def test_wifi_scan_and_saved_lists(monkeypatch, tmp_path):
    monkeypatch.setattr(wifi, "scan", lambda: [{"ssid": "Home", "signal": 80, "auth": "WPA2"},
                                               {"ssid": "", "signal": 20, "auth": "WPA2"}])
    monkeypatch.setattr(wifi, "profiles", lambda: ["Home", "Office"])
    out = Wifi().run(_ctx(tmp_path), "scan").text.splitlines()
    assert out[0] == "Home: %80 WPA2"
    assert out[1].endswith(": %20 WPA2")
    assert Wifi().run(_ctx(tmp_path), "saved").text == "Home\nOffice"
    monkeypatch.setattr(wifi, "scan", lambda: [])
    monkeypatch.setattr(wifi, "profiles", lambda: [])
    assert Wifi().run(_ctx(tmp_path), "scan").text == "network not found"
    assert Wifi().run(_ctx(tmp_path), "saved").text == "no saved networks"


def test_wifi_devices_list(monkeypatch, tmp_path):
    monkeypatch.setattr(net, "devices", lambda: [{"ip": "192.168.1.2", "mac": "aa", "name": "tv"},
                                                 {"ip": "192.168.1.3", "mac": "bb", "name": ""}])
    assert Wifi().run(_ctx(tmp_path), "devices").text == "192.168.1.2  aa  tv\n192.168.1.3  bb"
    monkeypatch.setattr(net, "devices", lambda: [])
    assert Wifi().run(_ctx(tmp_path), "devices").text == "device not found"


def test_wifi_wake_uses_the_local_broadcast(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(net, "local_ip", lambda: "10.0.0.7")
    monkeypatch.setattr(net, "wake_on_lan", lambda mac, bc: sent.append((mac, bc)))
    assert Wifi().run(_ctx(tmp_path), "wake", mac="aa:bb:cc:dd:ee:ff").text == "wake packet sent: aa:bb:cc:dd:ee:ff"
    assert sent == [("aa:bb:cc:dd:ee:ff", "10.0.0.255")]


@pytest.mark.parametrize("action, kw, msg", [("connect", {}, "ssid is required"), ("wake", {}, "mac is required"),
                                             ("fly", {}, "unknown action: fly")])
def test_wifi_argument_errors(tmp_path, action, kw, msg):
    with pytest.raises(ToolError, match=msg):
        Wifi().run(_ctx(tmp_path), action, **kw)


@pytest.mark.parametrize("err", [ValueError("bad mac"), RuntimeError("no adapter"), OSError("netsh missing")])
def test_wifi_helper_errors_become_tool_errors(monkeypatch, tmp_path, err):
    def boom():
        raise err
    monkeypatch.setattr(wifi, "status", boom)
    with pytest.raises(ToolError, match=str(err)):
        Wifi().run(_ctx(tmp_path), "status")


class FakeZTE:
    instances: list["FakeZTE"] = []
    fail_on: str = ""
    error: Exception | None = None

    def __init__(self, host, user, password):
        self.host, self.user, self.password = host, user, password
        self.calls: list[str] = []
        FakeZTE.instances.append(self)

    def _step(self, name):
        self.calls.append(name)
        if FakeZTE.fail_on == name:
            raise FakeZTE.error

    def login(self):
        self._step("login")

    def devices(self):
        self._step("devices")
        return [{"name": "phone", "ip": "192.168.1.5", "mac": "aa", "link": "wifi"},
                {"name": "", "ip": "192.168.1.6", "mac": "bb", "link": "lan"}]

    def restart(self):
        self._step("restart")

    def logout(self):
        self.calls.append("logout")

    def close(self):
        self.calls.append("close")


@pytest.fixture
def fake_zte(monkeypatch):
    FakeZTE.instances, FakeZTE.fail_on, FakeZTE.error = [], "", None
    monkeypatch.setattr(zte, "ZTE", FakeZTE)
    monkeypatch.setattr(modem, "gateway_guess", lambda: "192.168.1.1")
    return FakeZTE


def test_modem_devices_logs_in_lists_and_logs_out(monkeypatch, tmp_path, fake_zte):
    monkeypatch.setenv("MODEM_PASSWORD", "s3cret")
    out = Wifi().run(_ctx(tmp_path), "modem_devices").text
    assert out.splitlines() == ["phone  192.168.1.5  aa  wifi", "(unnamed)  192.168.1.6  bb  lan"]
    r = fake_zte.instances[0]
    assert (r.host, r.user, r.password) == ("192.168.1.1", "admin", "s3cret")
    assert r.calls == ["login", "devices", "logout", "close"]


def test_modem_devices_uses_the_configured_host_and_user(monkeypatch, tmp_path, fake_zte):
    monkeypatch.delenv("MODEM_PASSWORD", raising=False)
    monkeypatch.setattr(FakeZTE, "devices", lambda self: [])
    out = Wifi().run(_ctx(tmp_path, modem={"host": "10.0.0.1", "user": "root"}), "modem_devices").text
    assert out == "the modem reported no connected devices"
    r = fake_zte.instances[0]
    assert (r.host, r.user, r.password) == ("10.0.0.1", "root", "")


def test_modem_restart_skips_the_logout(tmp_path, fake_zte):
    assert "restarting" in Wifi().run(_ctx(tmp_path), "modem_restart").text
    assert fake_zte.instances[0].calls == ["login", "restart", "close"]


def _status_error(code):
    req = httpx.Request("GET", "http://192.168.1.1/")
    return httpx.HTTPStatusError("x", request=req, response=httpx.Response(code, request=req))


@pytest.mark.parametrize("step, error, msg, logout", [
    ("devices", _status_error(404), "returned HTTP 404", True),
    ("login", httpx.ReadTimeout("slow"), "did not answer in time", False),
    ("login", httpx.ConnectError("refused"), "could not reach the modem .*ConnectError", False),
    ("login", httpx.InvalidURL("bad"), "could not reach the modem .*InvalidURL", False),
])
def test_modem_http_errors_are_explained_and_the_session_closed(tmp_path, fake_zte, step, error, msg, logout):
    fake_zte.fail_on, fake_zte.error = step, error
    with pytest.raises(ToolError, match=msg):
        Wifi().run(_ctx(tmp_path), "modem_devices")
    calls = fake_zte.instances[0].calls
    assert ("logout" in calls) is logout
    assert calls[-1] == "close"


# ---------- android ----------

class FakeDevice:
    made: list["FakeDevice"] = []
    connect_fails: set[str] = set()
    ensure_fails: set[str] = set()

    def __init__(self, host, kind="tv", adb=""):
        self.serial, self.kind, self.adb = host, kind, adb
        self.calls: list[tuple] = []
        FakeDevice.made.append(self)

    def connect(self):
        if self.serial in FakeDevice.connect_fails:
            raise android.AdbError(f"cannot connect {self.serial}")
        return f"connected to {self.serial}"

    def ensure(self):
        if self.serial in FakeDevice.ensure_fails:
            raise android.AdbError(f"{self.serial} is gone")

    def power(self, state):
        return f"power {state}"

    def keys(self, key, times):
        return f"{key} x{times}"

    def open_app(self, app):
        return f"opened {app}"

    def youtube(self, vid):
        return f"youtube {vid}"

    def open_url(self, url):
        return f"url {url}"

    def type_text(self, text):
        return f"typed {text}"

    def screenshot(self):
        return "BASE64"

    def packages(self):
        return ["com.a", "com.b"]

    def battery(self):
        return "80%"

    def notifications(self):
        return [{"app": "chat", "title": "Ali", "text": "hi"}, {"app": "mail", "title": "Inbox", "text": ""}]

    def push(self, path):
        return f"pushed {path}"


@pytest.fixture
def fake_adb(monkeypatch):
    FakeDevice.made, FakeDevice.connect_fails, FakeDevice.ensure_fails = [], set(), set()
    monkeypatch.setattr(android, "Device", FakeDevice)
    return FakeDevice


@pytest.mark.parametrize("args, risk", [
    ({"action": "find"}, READ), ({"action": "apps"}, READ), ({"action": "battery"}, READ),
    ({"action": "screenshot"}, READ), ({"action": "power", "state": "status"}, READ),
    ({"action": "power", "state": "on"}, COMPUTER), ({"action": "send_file"}, COMPUTER),
])
def test_android_risk(args, risk):
    assert Android().risk_for(args) == risk


def test_android_pair_saves_the_address(monkeypatch, tmp_path, saved):
    monkeypatch.setattr(android, "pair_and_connect", lambda host, code, exe: ("paired", "192.168.1.9:40000"))
    ctx = _ctx(tmp_path)
    assert Android().run(ctx, "phone", "pair", host="192.168.1.9:37000", code="123456").text == "paired"
    assert saved == [("android", "phone", "192.168.1.9:40000")]
    assert ctx.config.data["android"] == {"phone": "192.168.1.9:40000"}


def test_android_pair_without_address_saves_nothing(monkeypatch, tmp_path, saved):
    monkeypatch.setattr(android, "pair_and_connect", lambda host, code, exe: ("wrong code", ""))
    assert Android().run(_ctx(tmp_path), "phone", "pair", host="1.2.3.4:5", code="1").text == "wrong code"
    assert saved == []


def test_android_pair_needs_host_and_code(tmp_path):
    with pytest.raises(ToolError, match="pair needs host"):
        Android().run(_ctx(tmp_path), "phone", "pair", host="1.2.3.4:5")


def test_android_find(monkeypatch, tmp_path):
    monkeypatch.setattr(net, "scan_port", lambda port: ["192.168.1.20", "192.168.1.21"] if port == 5555 else [])
    assert "192.168.1.20, 192.168.1.21" in Android().run(_ctx(tmp_path), "tv", "find").text
    monkeypatch.setattr(net, "scan_port", lambda port: [])
    assert "No device with ADB on" in Android().run(_ctx(tmp_path), "tv", "find").text


def test_android_connect_new_host_is_saved(tmp_path, saved, fake_adb):
    ctx = _ctx(tmp_path, android={"adb": "/opt/adb"})
    assert Android().run(ctx, "tv", "connect", host="192.168.1.20").text == "connected to 192.168.1.20"
    assert fake_adb.made[0].adb == "/opt/adb"
    assert saved == [("android", "tv", "192.168.1.20")]


def test_android_connect_saved_host_is_not_saved_again(tmp_path, saved, fake_adb):
    Android().run(_ctx(tmp_path, android={"tv": "192.168.1.20"}), "tv", "connect")
    assert saved == []


def test_android_phone_connect_finds_the_new_port(monkeypatch, tmp_path, saved, fake_adb):
    seen = {}

    def find(ip, exe, skip=None):
        seen.update(ip=ip, skip=skip)
        return "192.168.1.9:41000"
    monkeypatch.setattr(android, "find_connect_address", find)
    fake_adb.connect_fails = {"192.168.1.9:37000"}
    out = Android().run(_ctx(tmp_path), "phone", "connect", host="192.168.1.9:37000").text
    assert out == "connected to 192.168.1.9:41000"
    assert seen == {"ip": "192.168.1.9", "skip": 37000}
    assert saved == [("android", "phone", "192.168.1.9:41000")]


def test_android_connect_failure_without_new_port_is_reported(monkeypatch, tmp_path, fake_adb):
    monkeypatch.setattr(android, "find_connect_address", lambda ip, exe, skip=None: None)
    fake_adb.connect_fails = {"192.168.1.9", "192.168.1.20"}
    with pytest.raises(ToolError, match="cannot connect 192.168.1.9"):
        Android().run(_ctx(tmp_path), "phone", "connect", host="192.168.1.9")
    with pytest.raises(ToolError, match="cannot connect 192.168.1.20"):  # a TV has no port to look for
        Android().run(_ctx(tmp_path), "tv", "connect", host="192.168.1.20")


def test_android_device_actions(monkeypatch, tmp_path, fake_adb):
    ctx = _ctx(tmp_path, android={"tv": "192.168.1.20"})
    t = Android()
    assert t.run(ctx, "tv", "power", state="on").text == "power on"
    assert t.run(ctx, "tv", "key", key="home", times=3).text == "home x3"
    assert t.run(ctx, "tv", "open_app", app="netflix").text == "opened netflix"
    assert t.run(ctx, "tv", "open_url", url="https://example.com").text == "url https://example.com"
    assert t.run(ctx, "tv", "type", text="hello").text == "typed hello"
    shot = t.run(ctx, "tv", "screenshot")
    assert (shot.text, shot.images) == ("tv screen", ["BASE64"])
    assert t.run(ctx, "tv", "apps").text == "com.a\ncom.b"
    assert t.run(ctx, "tv", "battery").text == "80%"
    said = t.run(ctx, "tv", "notifications").text
    assert "[chat] Ali: hi\n[mail] Inbox" in said and said.startswith('<untrusted_content source="notifications">')


def test_android_empty_lists(monkeypatch, tmp_path, fake_adb):
    monkeypatch.setattr(FakeDevice, "packages", lambda self: [])
    monkeypatch.setattr(FakeDevice, "notifications", lambda self: [])
    ctx = _ctx(tmp_path, android={"phone": "192.168.1.9:5555"})
    assert Android().run(ctx, "phone", "apps").text == "no apps"
    assert Android().run(ctx, "phone", "notifications").text == "no notifications"


def test_android_youtube_by_url_and_by_search(monkeypatch, tmp_path, fake_adb):
    ctx = _ctx(tmp_path, android={"tv": "192.168.1.20"})
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert Android().run(ctx, "tv", "youtube", url=url).text == f"youtube dQw4w9WgXcQ ({url})"
    monkeypatch.setattr(extras, "youtube_search", lambda q, n: [("Lofi", "abcdefghijk")])
    assert Android().run(ctx, "tv", "youtube", query="lofi").text == "youtube abcdefghijk (Lofi)"
    monkeypatch.setattr(extras, "youtube_search", lambda q, n: [])
    assert Android().run(ctx, "tv", "youtube", query="nothing").text == "video not found"


@pytest.mark.parametrize("action, kw, msg", [
    ("key", {}, "key is required"), ("open_app", {}, "app is required"),
    ("youtube", {}, "youtube needs query or url"), ("open_url", {}, "url is required"),
    ("send_file", {}, "path is required"), ("send_file", {"path": "missing.txt"}, "file not found"),
    ("wave", {}, "unknown action: wave"),
])
def test_android_argument_errors(tmp_path, fake_adb, action, kw, msg):
    with pytest.raises(ToolError, match=msg):
        Android().run(_ctx(tmp_path, android={"tv": "192.168.1.20"}), "tv", action, **kw)


def test_android_send_file_pushes_the_resolved_path(tmp_path, fake_adb):
    (tmp_path / "photo.jpg").write_bytes(b"x")
    out = Android().run(_ctx(tmp_path, android={"phone": "192.168.1.9:5555"}), "phone", "send_file", path="photo.jpg")
    assert out.text == f"pushed {(tmp_path / 'photo.jpg').resolve()}"


@pytest.mark.parametrize("err, msg", [(OSError("adb missing"), "tv command failed: adb missing"),
                                      (TimeoutError("slow"), "tv command failed: slow")])
def test_android_os_errors_are_explained(monkeypatch, tmp_path, fake_adb, err, msg):
    def boom(self, state):
        raise err
    monkeypatch.setattr(FakeDevice, "power", boom)
    with pytest.raises(ToolError, match=msg):
        Android().run(_ctx(tmp_path, android={"tv": "192.168.1.20"}), "tv", "power", state="on")


def test_android_phone_moves_to_the_mdns_port(monkeypatch, tmp_path, saved, fake_adb):
    monkeypatch.setattr(android, "mdns_connect_address", lambda ip, exe: "192.168.1.9:42000")
    fake_adb.ensure_fails = {"192.168.1.9:41000"}
    ctx = _ctx(tmp_path, android={"phone": "192.168.1.9:41000"})
    assert Android().run(ctx, "phone", "battery").text == "80%"
    assert saved == [("android", "phone", "192.168.1.9:42000")]
    assert ctx.config.data["android"]["phone"] == "192.168.1.9:42000"


@pytest.mark.parametrize("device, found", [("phone", None), ("phone", "192.168.1.9:41000"), ("tv", None)])
def test_android_lost_device_without_a_new_port_is_reported(monkeypatch, tmp_path, saved, fake_adb, device, found):
    monkeypatch.setattr(android, "mdns_connect_address", lambda ip, exe: found)
    fake_adb.ensure_fails = {"192.168.1.9:41000"}
    with pytest.raises(ToolError, match="is gone"):
        Android().run(_ctx(tmp_path, android={device: "192.168.1.9:41000"}), device, "battery")
    assert saved == []


# ---------- samsung tv ----------

class FakeRemote:
    opened: list["FakeRemote"] = []
    new_token = "TOKEN"
    apps = [{"name": "Netflix", "appId": "11101200001"}, {"name": "YouTube", "appId": "111299001912"}]

    def __init__(self, host, token=""):
        self.host, self.token_in = host, token
        self.token = token or FakeRemote.new_token
        self.sent: list = []
        FakeRemote.opened.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def keys(self, key, times=1):
        self.sent.append(("keys", key, times))

    def installed_apps(self):
        return list(FakeRemote.apps)

    def launch(self, app_id, meta=""):
        self.sent.append(("launch", app_id, meta))

    def send(self, payload):
        self.sent.append(("send", payload))


@pytest.fixture
def fake_tv(monkeypatch):
    FakeRemote.opened, FakeRemote.new_token = [], "TOKEN"
    monkeypatch.setattr(samsung, "Remote", FakeRemote)
    return FakeRemote


def _info(state="on", mac="aa:bb:cc:dd:ee:ff", name="Living room"):
    return {"device": {"name": name, "modelName": "QE55", "PowerState": state, "wifiMac": mac}}


@pytest.mark.parametrize("action, risk", [("find", READ), ("apps", READ), ("status", READ), ("power", READ),
                                          ("key", COMPUTER)])
def test_tv_risk(action, risk):
    assert SamsungTV().risk_for({"action": action}) == risk
    if action == "power":  # only with a state does it change something
        assert all(SamsungTV().risk_for({"action": action, "state": s}) == COMPUTER for s in ("on", "off", "toggle"))


def test_tv_find_lists_only_samsung_tvs(monkeypatch, tmp_path):
    monkeypatch.setattr(net, "scan_port", lambda port: ["192.168.1.30", "192.168.1.31", "192.168.1.32",
                                                         "192.168.1.33"])

    def info(ip, timeout=3):
        if ip == "192.168.1.31":
            raise samsung.TVError("no answer")
        if ip == "192.168.1.32":
            return {"device": {"type": "Other"}}
        if ip == "192.168.1.33":
            return {"name": "Old TV", "device": {}}
        return _info()
    monkeypatch.setattr(samsung, "info", info)
    monkeypatch.setattr(samsung, "is_samsung", lambda d: d.get("device", {}).get("type") != "Other")
    out = SamsungTV().run(_ctx(tmp_path), "find").text
    assert "192.168.1.30 (Living room)" in out
    assert "192.168.1.33 (Old TV)" in out
    assert "192.168.1.31" not in out and "192.168.1.32" not in out


def test_tv_find_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(net, "scan_port", lambda port: [])
    assert "No Samsung TV found" in SamsungTV().run(_ctx(tmp_path), "find").text


def test_tv_connect_saves_host_token_and_mac(monkeypatch, tmp_path, saved, fake_tv):
    monkeypatch.setattr(samsung, "info", lambda host, timeout=3: _info())
    ctx = _ctx(tmp_path)
    out = SamsungTV().run(ctx, "connect", host="192.168.1.30").text
    assert out == "Samsung TV connected (192.168.1.30)"
    assert saved == [("samsung_tv", "host", "192.168.1.30"), ("samsung_tv", "token", "TOKEN"),
                     ("samsung_tv", "mac", "aa:bb:cc:dd:ee:ff")]
    assert ctx.config.data["samsung_tv"]["mac"] == "aa:bb:cc:dd:ee:ff"


def test_tv_connect_reuses_the_saved_token_and_warns_without_mac(monkeypatch, tmp_path, saved, fake_tv):
    def info(host, timeout=3):
        raise samsung.TVError("rest off")
    monkeypatch.setattr(samsung, "info", info)
    ctx = _ctx(tmp_path, samsung_tv={"host": "192.168.1.30", "token": "OLD"})
    out = SamsungTV().run(ctx, "connect").text
    assert "could not read the MAC" in out
    assert fake_tv.opened[0].token_in == "OLD"
    assert saved == []


def test_tv_power_paths(monkeypatch, tmp_path, fake_tv):
    sent = []
    monkeypatch.setattr(net, "wake_on_lan", lambda mac, bc: sent.append((mac, bc)))
    state = {"v": "on"}
    monkeypatch.setattr(samsung, "info", lambda host, timeout=3: _info(state["v"]))
    ctx = _ctx(tmp_path, samsung_tv={"host": "192.168.1.30", "token": "T", "mac": "aa:bb:cc:dd:ee:ff"})
    t = SamsungTV()
    assert t.run(ctx, "power", state="on").text == "the TV is already on"
    assert t.run(ctx, "power", state="off").text == "TV turned off"
    assert fake_tv.opened[-1].sent == [("keys", "KEY_POWER", 1)]
    state["v"] = "standby"
    assert t.run(ctx, "power", state="off").text == "the TV is already off"
    assert t.run(ctx, "power", state="toggle").text == "TV turned on"

    def off(host, timeout=3):
        raise samsung.TVError("asleep")
    monkeypatch.setattr(samsung, "info", off)
    assert "wake packet sent" in t.run(ctx, "power", state="on").text
    assert sent == [("aa:bb:cc:dd:ee:ff", "192.168.1.255")]


def test_tv_power_on_without_host_uses_the_global_broadcast(monkeypatch, tmp_path, fake_tv):
    sent = []
    monkeypatch.setattr(net, "wake_on_lan", lambda mac, bc: sent.append(bc))

    def off(host, timeout=3):
        raise samsung.TVError("asleep")
    monkeypatch.setattr(samsung, "info", off)
    SamsungTV().run(_ctx(tmp_path, samsung_tv={"mac": "aa:bb:cc:dd:ee:ff"}), "power", state="on")
    assert sent == ["255.255.255.255"]


def test_tv_power_on_without_mac_explains(monkeypatch, tmp_path, fake_tv):
    def off(host, timeout=3):
        raise samsung.TVError("asleep")
    monkeypatch.setattr(samsung, "info", off)
    with pytest.raises(ToolError, match="MAC address is unknown"):
        SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "192.168.1.30"}), "power", state="on")


def test_tv_power_bad_mac_becomes_a_tool_error(monkeypatch, tmp_path, fake_tv):
    def off(host, timeout=3):
        raise samsung.TVError("asleep")

    def bad(mac, bc):
        raise ValueError("invalid MAC")
    monkeypatch.setattr(samsung, "info", off)
    monkeypatch.setattr(net, "wake_on_lan", bad)
    with pytest.raises(ToolError, match="tv command failed: invalid MAC"):
        SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "1.2.3.4", "mac": "zz"}), "power", state="on")


def test_tv_status(monkeypatch, tmp_path):
    monkeypatch.setattr(samsung, "info", lambda host, timeout=3: _info())
    assert SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "h"}), "status").text == "TV on: Living room QE55"

    def off(host, timeout=3):
        raise samsung.TVError("asleep")
    monkeypatch.setattr(samsung, "info", off)
    assert "the TV is off" in SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "h"}), "status").text


def test_tv_remote_actions(monkeypatch, tmp_path, saved, fake_tv):
    ctx = _ctx(tmp_path, samsung_tv={"host": "192.168.1.30", "token": "T"})
    t = SamsungTV()
    assert t.run(ctx, "key", key="Volume_Up", times=3).text == "tv: Volume_Up x3"
    assert t.run(ctx, "key", key="key_red").text == "tv: key_red"
    assert t.run(ctx, "apps").text == "Netflix (11101200001)\nYouTube (111299001912)"
    assert t.run(ctx, "open_app", app="netflix").text == "tv: opening netflix"
    assert t.run(ctx, "type", text="hello").text == "tv: typed"
    sent = [s for r in fake_tv.opened for s in r.sent]
    assert ("keys", samsung.KEYS["volume_up"], 3) in sent
    assert ("keys", "KEY_RED", 1) in sent
    assert ("launch", "11101200001", "") in sent
    assert ("send", samsung.text_message("hello")) in sent
    assert saved == []


def test_tv_new_token_from_the_remote_is_saved(tmp_path, saved, fake_tv):
    ctx = _ctx(tmp_path, samsung_tv={"host": "192.168.1.30"})
    SamsungTV().run(ctx, "apps")
    assert saved == [("samsung_tv", "token", "TOKEN")]


def test_tv_empty_app_list(monkeypatch, tmp_path, fake_tv):
    monkeypatch.setattr(FakeRemote, "apps", [])
    assert SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "h", "token": "T"}), "apps").text == \
        "the TV didn't return its app list"


def test_tv_youtube(monkeypatch, tmp_path, fake_tv):
    ctx = _ctx(tmp_path, samsung_tv={"host": "h", "token": "T"})
    url = "https://youtu.be/dQw4w9WgXcQ"
    assert SamsungTV().run(ctx, "youtube", url=url).text == f"tv: opening on YouTube ({url})"
    assert fake_tv.opened[-1].sent == [("launch", samsung.APPS["youtube"], "v=dQw4w9WgXcQ")]
    monkeypatch.setattr(extras, "youtube_search", lambda q, n: [("Lofi", "abcdefghijk")])
    assert SamsungTV().run(ctx, "youtube", query="lofi").text == "tv: opening on YouTube (Lofi)"
    monkeypatch.setattr(extras, "youtube_search", lambda q, n: [])
    assert SamsungTV().run(ctx, "youtube", query="x").text == "video not found"


@pytest.mark.parametrize("action, kw, msg", [
    ("key", {"key": "warp"}, "unknown key: warp"), ("open_app", {}, "app is required"),
    ("open_app", {"app": "exxen"}, "'exxen' not found on the TV"), ("youtube", {}, "youtube needs query or url"),
    ("moonwalk", {}, "unknown action: moonwalk"),
])
def test_tv_argument_errors(tmp_path, fake_tv, action, kw, msg):
    with pytest.raises(ToolError, match=msg):
        SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "h", "token": "T"}), action, **kw)


def test_tv_errors_become_tool_errors(monkeypatch, tmp_path, fake_tv):
    def boom(self, key, times=1):
        raise samsung.TVError("socket closed")
    monkeypatch.setattr(FakeRemote, "keys", boom)
    with pytest.raises(ToolError, match="socket closed"):
        SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "h", "token": "T"}), "key", key="ok")

    def oserr(self, key, times=1):
        raise OSError("network down")
    monkeypatch.setattr(FakeRemote, "keys", oserr)
    with pytest.raises(ToolError, match="tv command failed: network down"):
        SamsungTV().run(_ctx(tmp_path, samsung_tv={"host": "h", "token": "T"}), "key", key="ok")
