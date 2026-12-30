"""End-to-end TLS checks with disposable identities and a loopback socket only."""

import errno
import hashlib
import http.client
import json
import socket
import ssl
import threading
import time
import unittest
from contextlib import contextmanager
from importlib.util import find_spec
from ipaddress import IPv4Network
from pathlib import Path
from unittest.mock import patch

if find_spec("qrcode") and find_spec("cryptography"):
    from healthrelay import receiver
else:
    receiver = None

_LOOPBACK = "127.0.0.1"


@contextmanager
def _running(accept):
    # Permit only loopback in this fixture. Never bind an actual network interface.
    with (
        patch.object(receiver, "_NETWORKS", (IPv4Network("127.0.0.0/8"),)),
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
    ):
        sock.bind((_LOOPBACK, 0))
        port = sock.getsockname()[1]
        server, pairing = receiver._server(_LOOPBACK, port, accept)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise TimeoutError("Receiver did not start")
                time.sleep(0.01)
            yield port, pairing, server
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            if thread.is_alive():
                raise TimeoutError("Receiver did not stop")


@unittest.skipIf(receiver is None, "Install the sync extra to test HTTPS uploads")
class ReceiverTests(unittest.TestCase):
    def test_restrict_listener_and_output(self):
        for host in (
            "0.0.0.0",
            "localhost",
            "127.0.0.1",
            "172.32.0.1",
            "169.254.0.1",
            "::1",
            "8.8.8.8",
        ):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "private IPv4"):
                receiver.serve(host, 8787, self.fail)
        with patch.object(receiver.sys.stdout, "isatty", return_value=False):
            for host in ("192.168.1.2", "172.16.0.1", "172.31.5.5", "10.1.2.3"):
                with self.subTest(host=host), self.assertRaisesRegex(ValueError, "interactive"):
                    receiver.serve(host, 8787, self.fail)
        with self.assertRaisesRegex(ValueError, "port"):
            receiver.serve("192.168.0.3", 0, self.fail)

    def test_busy_default_port_uses_actual_port_and_respects_explicit_choice(self):
        import io
        from unittest.mock import Mock

        host = "192.168.1.10"
        fake_server = Mock()
        output = io.StringIO()
        output.isatty = lambda: True
        with (
            patch.object(receiver.sys, "stdout", output),
            patch.object(receiver.socket, "socket") as factory,
            patch.object(receiver.qrcode, "QRCode"),
            patch.object(receiver, "_server", return_value=(fake_server, {})) as make,
        ):
            sock = factory.return_value.__enter__.return_value
            sock.bind.side_effect = [OSError(errno.EADDRINUSE, "busy"), None]
            sock.getsockname.return_value = (host, 50001)
            ready = Mock()
            receiver.serve(host, None, self.fail, before_pairing=ready)
            ready.assert_called_once_with()
            self.assertEqual(
                [c.args[0] for c in sock.bind.call_args_list], [(host, 8787), (host, 0)]
            )
            make.assert_called_once_with(host, 50001, self.fail)
            fake_server.run.assert_called_once_with(sockets=[sock])
            sock.bind.side_effect = OSError(errno.EADDRINUSE, "busy")
            with self.assertRaisesRegex(ValueError, "in use"):
                receiver.serve(host, 8787, self.fail, before_pairing=ready)
            ready.assert_called_once_with()
            sock.bind.side_effect = OSError(errno.EADDRNOTAVAIL, "unavailable")
            with self.assertRaises(OSError):
                receiver.serve(host, None, self.fail)
            self.assertEqual(make.call_count, 1)

    def test_pairing_rotates_and_temporary_files_are_gone(self):
        first, a = receiver._server(_LOOPBACK, 8787, self.fail)
        second, b = receiver._server(_LOOPBACK, 8787, self.fail)
        self.assertNotEqual(a["pin"], b["pin"])
        self.assertNotEqual(a["token"], b["token"])
        self.assertRegex(a["token"], r"^[A-Za-z0-9_-]{43}$")
        for server in (first, second):
            self.assertFalse(Path(server.config.ssl_certfile).exists())
            self.assertFalse(server.config.access_log)
            self.assertFalse(server.config.proxy_headers)

    def test_pinned_upload_only(self):
        accepted = []

        def accept(payload):
            if "invalid" in payload:
                raise ValueError("private sample")
            if "broken" in payload:
                raise RuntimeError("private sample")
            accepted.append(payload)

        with _running(accept) as (port, pairing, _):
            self.assertEqual(pairing["url"], f"https://{_LOOPBACK}:{port}/v1/sync")
            pem = ssl.get_server_certificate((_LOOPBACK, port), timeout=3)
            der = ssl.PEM_cert_to_DER_cert(pem)
            self.assertEqual(hashlib.sha256(der).hexdigest(), pairing["pin"])
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cadata=pem)

            def request(body=b"{}", path="/v1/sync", method="POST", **extra):
                headers = {
                    "Authorization": f"Bearer {pairing['token']}",
                    "Content-Type": "application/json",
                }
                headers.update(extra)
                connection = http.client.HTTPSConnection(
                    _LOOPBACK, port, context=context, timeout=5
                )
                try:
                    connection.request(method, path, body, headers)
                    response = connection.getresponse()
                    self.assertEqual(response.read(), b"")
                    self.assertIsNone(response.getheader("Location"))
                    return response.status
                finally:
                    connection.close()

            self.assertEqual(request(method="GET"), 405)
            self.assertEqual(request(path="/v1/sync/"), 404)
            self.assertEqual(request(path="/v1/sync?x=1"), 404)
            self.assertEqual(request(Authorization="Bearer wrong"), 401)
            self.assertEqual(request(Origin="https://example.org"), 403)
            self.assertEqual(request(Host="other.example.org"), 403)
            self.assertEqual(request(**{"Content-Type": "text/plain"}), 415)
            self.assertEqual(request(**{"X-Forwarded-For": _LOOPBACK}), 403)
            for bad in (b"[]", b"not JSON", b"\xff", b'{"x":NaN}', b'{"invalid":1}'):
                with self.subTest(body=bad):
                    self.assertEqual(request(bad), 400)
            self.assertEqual(request(b'{"broken":1}'), 500)
            with patch.object(receiver, "_MAX_BYTES", 3):
                self.assertEqual(request([b"{ ", b" }"]), 413)
            self.assertEqual(accepted, [])
            payload = {"version": 1, "records": []}
            self.assertEqual(request(json.dumps(payload).encode()), 200)
            self.assertEqual(accepted, [payload])
