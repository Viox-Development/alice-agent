"""alice/home/wifi.py macOS paths and alice/home/modem.py discovery and parsing edges, with no real network."""

from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from alice.home import modem, wifi


# ------------------------------------------------------------------ wifi on macOS
def test_networksetup_missing_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(wifi.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="networksetup not found"):
        wifi._ns("-listallhardwareports")


def test_mac_without_a_wifi_port_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(wifi, "_ns", lambda *a, **kw: "Hardware Port: Ethernet\nDevice: en1\n")
    with pytest.raises(RuntimeError, match="Wi-Fi device not found"):
        wifi._mac_dev()


def test_status_on_a_mac_that_is_not_connected(monkeypatch):
    calls = []

    def ns(*args, **kw):
        calls.append(args)
        if args[0] == "-listallhardwareports":
            return "Hardware Port: Wi-Fi\nDevice: en0\n"
        return "You are not associated with an AirPort network.\n"

    monkeypatch.setattr(wifi, "_mac", lambda: True)
    monkeypatch.setattr(wifi, "_ns", ns)
    assert wifi.status() == "Not connected to Wi-Fi."
    assert calls == [("-listallhardwareports",), ("-getairportnetwork", "en0")]


def test_mac_network_list_ends_at_the_next_top_level_section():
    text = "\n".join([
        "Wi-Fi:",
        "      Interfaces:",
        "        en0:",
        "          Other Local Wi-Fi Networks:",
        "            Home_5G:",
        "              Security: WPA2 Personal",
        "              Signal / Noise: -50 dBm / -90 dBm",
        "            Cafe:",
        "              Security: None",
        "              Signal / Noise: -80 dBm / -90 dBm",
        "        awdl0:",  # another interface: not a network
        "            Ghost:",
        "              Signal / Noise: -10 dBm / -90 dBm",
    ])
    assert wifi.parse_mac_networks(text) == [
        {"ssid": "Home_5G", "signal": 100, "auth": "WPA2 Personal"},
        {"ssid": "Cafe", "signal": 40, "auth": "None"},
    ]


# ------------------------------------------------------------------ modem
class FakeSock:
    def __init__(self, replies):
        self.replies, self.sent, self.closed = list(replies), [], False

    def settimeout(self, t):
        pass

    def sendto(self, msg, addr):
        self.sent.append(addr)

    def recvfrom(self, n):
        r = self.replies.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r, ("192.168.1.1", 1900)

    def close(self):
        self.closed = True


def test_discover_waits_through_quiet_moments_and_dedupes_locations(monkeypatch):
    reply = b"HTTP/1.1 200 OK\r\nLOCATION: http://192.168.1.1:5000/rootDesc.xml\r\n\r\n"
    sock = FakeSock([socket.timeout(), reply, reply, b"HTTP/1.1 200 OK\r\n\r\n", OSError("network down")])
    fake = SimpleNamespace(socket=lambda *a: sock, AF_INET=socket.AF_INET, SOCK_DGRAM=socket.SOCK_DGRAM,
                           IPPROTO_UDP=socket.IPPROTO_UDP, timeout=socket.timeout)
    monkeypatch.setattr(modem, "socket", fake)
    assert modem.discover(timeout=5) == ["http://192.168.1.1:5000/rootDesc.xml"]
    assert sock.sent == [modem.SSDP_ADDR] and sock.closed and sock.replies == []


def test_description_without_a_device_and_with_a_url_base():
    xml = f"""<root xmlns="urn:schemas-upnp-org:device-1-0">
      <URLBase>http://192.168.1.1:49000/</URLBase>
      <serviceList><service>
        <serviceType>{modem.WAN_COMMON}</serviceType>
        <controlURL>http://10.0.0.1:1234/ctl/CommonIfCfg?x=1</controlURL>
      </service></serviceList>
    </root>"""
    d = modem.parse_description(xml, "http://192.168.1.1:5000/rootDesc.xml")
    assert d["name"] == d["manufacturer"] == d["model"] == d["model_number"] == ""
    assert d["common"] == "http://192.168.1.1:49000/ctl/CommonIfCfg" and d["wan"] is None


@pytest.mark.parametrize("n,text", [(0, "0 B"), (1023, "1023 B"), (1536, "1.5 KB"), (5 * 1024**3, "5.0 GB"),
                                    (1024**4, "1.0 TB"), (3 * 1024**5, "3072.0 TB")])
def test_fmt_bytes(n, text):
    assert modem.fmt_bytes(n) == text
