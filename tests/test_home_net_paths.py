"""The local network helpers' remaining paths (alice/home/net.py): the computer's own address, a host that is not an
IP address, the UDP poke that fills the ARP table, and the sweep before reading it. No packet leaves the test."""

from __future__ import annotations

import pytest

from alice.home import net


class FakeSocket:
    """Records what a UDP socket was asked to do; sendto can be made to fail like an unreachable host."""

    made: list[FakeSocket] = []

    def __init__(self, *a, fail_send=False, name="192.168.1.20"):
        self.connected, self.sent, self.closed = None, [], False
        self.fail_send, self.name = fail_send, name
        FakeSocket.made.append(self)

    def connect(self, addr):
        self.connected = addr

    def getsockname(self):
        return (self.name, 50000)

    def sendto(self, data, addr):
        if self.fail_send:
            raise OSError("network is unreachable")
        self.sent.append((data, addr))

    def close(self):
        self.closed = True


@pytest.fixture
def sockets(monkeypatch):
    FakeSocket.made = []

    def use(**kw):
        monkeypatch.setattr(net.socket, "socket", lambda *a: FakeSocket(*a, **kw))
        return FakeSocket.made

    return use


def test_local_ip_reads_the_address_of_the_default_route(sockets):
    made = sockets(name="10.0.0.7")
    assert net.local_ip() == "10.0.0.7"
    assert made[0].connected == ("10.255.255.255", 1) and made[0].closed


@pytest.mark.parametrize("host", ["tv.local", "not-an-ip:5555", ""])
def test_network_mismatch_says_nothing_about_a_name_that_is_not_an_ip(host):
    assert net.network_mismatch(host, me="192.168.1.20") is None


def test_poke_sends_an_empty_packet_and_closes_the_socket(sockets):
    made = sockets()
    net._poke("192.168.1.5")
    assert made[0].sent == [(b"", ("192.168.1.5", 9))] and made[0].closed


def test_poke_to_an_unreachable_host_is_quiet(sockets):
    made = sockets(fail_send=True)
    net._poke("192.168.1.5")
    assert made[0].closed


def test_devices_sweeps_the_subnet_before_reading_the_arp_table(monkeypatch):
    poked: list[str] = []
    slept: list[float] = []
    monkeypatch.setattr(net, "local_ip", lambda: "192.168.1.20")
    monkeypatch.setattr(net, "_poke", poked.append)
    monkeypatch.setattr("time.sleep", slept.append)
    monkeypatch.setattr(net, "_hostname", lambda ip: "tv" if ip.endswith(".5") else "")
    arp = "? (192.168.1.5) at 0:1a:2b:3c:4d:5e on en0\n? (10.0.0.9) at aa:bb:cc:dd:ee:ff on en1\n"
    monkeypatch.setattr(net, "run", lambda cmd: type("P", (), {"stdout": arp})())
    found = net.devices()
    assert sorted(poked) == sorted(net.subnet_hosts("192.168.1.20")) and len(poked) == 253
    assert slept == [1.0]
    assert found == [{"ip": "192.168.1.5", "mac": "00:1a:2b:3c:4d:5e", "name": "tv"}]
