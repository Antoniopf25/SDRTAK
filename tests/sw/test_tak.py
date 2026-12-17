"""
Tests for the TAK client: enrollment, CoT events and the streaming link.

A local HTTPS server stands in for the enrollment API (it signs the CSR with a
throwaway CA and answers the way TAK Server 5.x / OpenTAKServer do), and a
local TLS server stands in for the streaming port. Nothing leaves this machine.

Run:
    python3 tests/sw/test_tak.py
"""

import base64
import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from utils import tak  # noqa: E402
from utils.logger import SignalDetection  # noqa: E402

USER, PASSWORD = "tester", "s3cret"


def openssl(*args):
    r = tak._run_openssl(list(args))
    assert r.returncode == 0, r.stderr
    return r


def make_ca(folder):
    """CA plus a server certificate signed by it."""
    ca, ca_key = os.path.join(folder, "ca.pem"), os.path.join(folder, "ca.key")
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
            "-keyout", ca_key, "-out", ca, "-subj", "/CN=Test CA")
    csr = os.path.join(folder, "srv.csr")
    crt, key = os.path.join(folder, "srv.pem"), os.path.join(folder, "srv.key")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", key,
            "-out", csr, "-subj", "/CN=takserver")
    openssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key,
            "-set_serial", "2", "-days", "2", "-out", crt)
    return ca, ca_key, crt, key


def bare(pem_path):
    with open(pem_path) as f:
        return "".join(l.strip() for l in f if "-----" not in l)


class FakeEnrollment(BaseHTTPRequestHandler):
    answer = "json"
    folder = ca = ca_key = None
    subject = None

    def log_message(self, *a):
        pass

    def _ok(self):
        want = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        if self.headers.get("Authorization") == want:
            return True
        self.send_response(401)
        self.end_headers()
        return False

    def _reply(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self._ok():
            self._reply(b'<certificateConfig><nameEntries>'
                        b'<nameEntry name="O" value="Test/Org"/>'
                        b'<nameEntry name="OU" value="Unit"/>'
                        b'</nameEntries></certificateConfig>')

    def do_POST(self):
        csr = self.rfile.read(int(self.headers["Content-Length"]))
        if not self._ok():
            return
        cls = type(self)
        csr_path = os.path.join(cls.folder, "in.csr")
        out = os.path.join(cls.folder, "out.pem")
        with open(csr_path, "wb") as f:
            f.write(csr)
        cls.subject = openssl("req", "-in", csr_path, "-noout", "-subject").stdout
        openssl("x509", "-req", "-in", csr_path, "-CA", cls.ca, "-CAkey",
                cls.ca_key, "-set_serial", "7", "-days", "2", "-out", out)
        if cls.answer == "json":
            self._reply(json.dumps({"signedCert": bare(out),
                                    "ca0": bare(cls.ca)}).encode())
        elif cls.answer == "xml":
            self._reply(f"<enrollment><signedCert>{bare(out)}</signedCert>"
                        f"<ca>{bare(cls.ca)}</ca></enrollment>".encode())
        else:
            self._reply(b"<html>not what you wanted</html>")


def enrollment_server(folder, ca, ca_key, crt, key):
    handler = type("H", (FakeEnrollment,), dict(folder=folder, ca=ca, ca_key=ca_key))
    srv = HTTPServer(("127.0.0.1", 0), handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    # Handshake in the request, so a client refusing us can't stop the server
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True,
                                 do_handshake_on_connect=False)
    srv.handle_error = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, handler


def key_matches(cert, key):
    a = openssl("x509", "-in", cert, "-noout", "-modulus").stdout
    b = openssl("rsa", "-in", key, "-noout", "-modulus").stdout
    return a == b


def test_enrollment():
    with tempfile.TemporaryDirectory() as folder:
        ca, ca_key, crt, key = make_ca(folder)
        srv, handler = enrollment_server(folder, ca, ca_key, crt, key)
        port = srv.server_address[1]

        def enroll(name, password=PASSWORD, ca_pem=ca, **kw):
            d = os.path.join(folder, name)
            os.makedirs(d, exist_ok=True)
            return d, tak.enroll_client_cert("127.0.0.1", port, ca_pem, USER,
                                             password, d, "sdr-test", **kw)

        for answer in ("json", "xml"):
            handler.answer = answer
            d, (cert, k) = enroll(answer)
            assert key_matches(cert, k), answer
            assert sorted(os.listdir(d)) == ["client.key", "client.pem"], os.listdir(d)
            subject = handler.subject.replace(" ", "")
            assert f"CN={USER}" in subject, subject
            assert "Test/Org" in subject, subject

        def refused(name, expect, **kw):
            try:
                enroll(name, **kw)
            except RuntimeError as e:
                assert expect in str(e), str(e)
            else:
                raise AssertionError(f"{name}: enrollment should have failed")
            # Nothing half-written that would look enrolled next time
            assert os.listdir(os.path.join(folder, name)) == []

        handler.answer = "json"
        refused("badpass", "wrong username or password", password="nope")
        refused("noca", "password was not sent", ca_pem="")
        enroll("insecure", ca_pem="", insecure=True)
        handler.answer = "junk"
        refused("junk", "no client certificate")
        srv.shutdown()
    print("  [PASS] enrollment: JSON, XML, wrong password, unknown CA, junk")


def test_find_ca():
    with tempfile.TemporaryDirectory() as folder:
        ca, ca_key, crt, key = make_ca(folder)
        for name in ("caCert.p12", "truststore-root.p12"):
            d = tempfile.mkdtemp(dir=folder)
            openssl("pkcs12", "-export", "-nokeys", "-in", ca, "-out",
                    os.path.join(d, name), "-passout", "pass:atakatak")
            assert "BEGIN CERTIFICATE" in open(tak.find_ca_pem(d)).read()
        d = tempfile.mkdtemp(dir=folder)
        openssl("pkcs12", "-export", "-inkey", key, "-in", crt, "-out",
                os.path.join(d, "user.p12"), "-passout", "pass:atakatak")
        assert tak.find_ca_pem(d) is None, "a client .p12 is not a CA"
    print("  [PASS] CA found in caCert.p12 and truststore*.p12")


def detection(**meta):
    return SignalDetection.create(
        signal_type="AIS", frequency_hz=162e6, power_db=-30.0,
        noise_floor_db=-60.0, channel="224000001", latitude=40.0,
        longitude=-3.0, metadata=json.dumps({"mmsi": "224000001", **meta}))


def test_cot_is_valid_xml():
    nasty = 'ROCK & ROLL <"1">\x00\x07'
    clean = 'ROCK & ROLL <"1">'
    root = ET.fromstring(tak.detection_to_cot(detection(name=nasty)))
    assert root.find("detail/contact").get("callsign") == clean
    # A name that is present but empty
    ET.fromstring(tak.detection_to_cot(detection(name=None)))
    points = [(40, -3, ""), (40.1, -3, ""), (40.2, -3, "")]
    for xml in (tak.trail_to_cot(nasty, points, "RemoteID"), tak.delete_cot(nasty),
                tak.identity_cot(nasty, nasty), tak.chat_cot("u", nasty, nasty)):
        ET.fromstring(xml)
    print("  [PASS] CoT stays valid XML with &, <, quotes and control bytes")


class FakeStream:
    """TLS server that records what it gets and can send data back."""

    def __init__(self, ca, crt, key):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(crt, key)
        self.ctx.load_verify_locations(ca)
        self.ctx.verify_mode = ssl.CERT_REQUIRED
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sessions = []
        self.conn = None
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                raw, _ = self.sock.accept()
                conn = self.ctx.wrap_socket(raw, server_side=True)
            except OSError:
                return
            data = bytearray()
            self.sessions.append(data)
            self.conn = conn
            threading.Thread(target=self._read, args=(conn, data), daemon=True).start()

    def _read(self, conn, data):
        try:
            while True:
                got = conn.recv(65536)
                if not got:
                    return
                data.extend(got)
        except OSError:
            pass

    def events(self, i=-1):
        text = bytes(self.sessions[i]).decode() if self.sessions else ""
        return [ET.fromstring(l) for l in text.splitlines() if l]


def wait(fn, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def test_streaming():
    with tempfile.TemporaryDirectory() as folder:
        ca, ca_key, crt, key = make_ca(folder)
        server = FakeStream(ca, crt, key)
        client = tak.TAKClient("127.0.0.1", server.port, crt, key, ca, "node-1")
        client.DRAIN_INTERVAL = 0.1
        client.RECONNECT_INTERVAL = 0.2
        client.position_fn = lambda: (40.5, -3.5)
        client.connect()
        client.send_detection(detection())
        client.send_chat("drone & co")
        assert wait(lambda: len(server.events()) >= 3)
        me, ship, chat = server.events()[:3]
        assert me.get("uid") == "sdr-node-1", "the sensor must introduce itself first"
        assert me.find("detail/contact").get("callsign") == "node-1"
        assert me.find("point").get("lat") == "40.5"
        assert ship.get("uid") == "sdr-AIS-224000001"
        assert chat.get("type") == "b-t-f"
        assert chat.find("detail/__chat/chatgrp").get("uid0") == "sdr-node-1"
        assert chat.find("detail/remarks").text == "drone & co"

        # 20 MB from the server: blocks for good if the client never reads
        done = threading.Event()

        def flood():
            for _ in range(20):
                server.conn.sendall(b"x" * 1_000_000)
            done.set()
        threading.Thread(target=flood, daemon=True).start()
        assert done.wait(20), "client is not reading what the server sends"
        assert client.connected and client.send_detection(detection())

        # Server hangs up: noticed without having to send, and reconnected
        server.conn.shutdown(socket.SHUT_RDWR)
        server.conn.close()
        assert wait(lambda: len(server.sessions) == 2 and server.events())
        assert server.events()[0].get("uid") == "sdr-node-1"
        client.close()
        server.sock.close()
    print("  [PASS] streaming: identity first, chat, inbound drained, reconnect")


if __name__ == "__main__":
    test_cot_is_valid_xml()
    test_find_ca()
    test_enrollment()
    test_streaming()
    print("All TAK tests passed")
