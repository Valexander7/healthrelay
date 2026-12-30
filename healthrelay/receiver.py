"""Optional, write-only iPhone receiver. A new pairing lasts one server run."""

import asyncio
import errno
import json
import secrets
import socket
import ssl
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address, IPv4Network

import qrcode
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import request_response

_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_MAX_BYTES = 16 * 1024 * 1024
_PATH = "/v1/sync"


def _private(host: str) -> bool:
    try:
        address = IPv4Address(host)
    except ValueError:
        return False
    return any(address in network for network in _NETWORKS)


def _identity(host: str, password: str) -> tuple[bytes, str]:
    """Issue a server-only leaf and return its encrypted PEM bundle and SHA-256 pin."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HealthRelay")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .issuer_name(name)
        .subject_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address(host))]),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password.encode()),
    )
    return pem + cert.public_bytes(serialization.Encoding.PEM), cert.fingerprint(
        hashes.SHA256()
    ).hex()


def _store(body: bytearray, accept: Callable[[dict], None]) -> None:
    def reject_constant(_: str):
        raise ValueError("Non-standard JSON number")

    payload = json.loads(body.decode("utf-8"), parse_constant=reject_constant)
    if not isinstance(payload, dict):
        raise TypeError("Expected an object")
    accept(payload)


def _app(authority: str, token: str, accept: Callable[[dict], None]):
    expected = f"Bearer {token}".encode()

    @request_response
    async def upload(request: Request) -> Response:
        headers = request.headers
        if (
            request.scope["scheme"] != "https"
            or not request.client
            or not _private(request.client.host)
            or headers.get("host") != authority
            or any(
                h in headers
                for h in (
                    "origin",
                    "referer",
                    "sec-fetch-mode",
                    "forwarded",
                    "x-forwarded-for",
                )
            )
        ):
            return Response(status_code=403)
        if request.scope["raw_path"] != _PATH.encode() or request.scope["query_string"]:
            return Response(status_code=404)
        if request.method != "POST":
            return Response(status_code=405, headers={"Allow": "POST"})
        auth = headers.getlist("authorization")
        if len(auth) != 1 or not secrets.compare_digest(auth[0].encode("latin-1"), expected):
            return Response(status_code=401)
        if (
            headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
            or "content-encoding" in headers
        ):
            return Response(status_code=415)

        body = bytearray()
        try:
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > _MAX_BYTES:
                        return Response(status_code=413)
                    body.extend(chunk)
        except (TimeoutError, ClientDisconnect):
            return Response(status_code=408)
        try:
            await run_in_threadpool(_store, body, accept)
        except (TypeError, ValueError, RecursionError):
            return Response(status_code=400)
        except Exception:  # noqa: BLE001
            # Errors can include private source names or measurements.
            return Response(status_code=500)
        return Response(status_code=200)

    return upload


def _server(
    host: str, port: int, accept: Callable[[dict], None]
) -> tuple[uvicorn.Server, dict[str, str]]:
    authority = f"{host}:{port}"
    token = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(32)
    pem, pin = _identity(host, password)

    # OpenSSL requires a filename. Remove the encrypted, owner-only bundle
    # immediately after loading the TLS context, before accepting any traffic.
    with tempfile.NamedTemporaryFile() as bundle:
        bundle.write(pem)
        bundle.flush()
        config = uvicorn.Config(
            _app(authority, token, accept),
            host=host,
            port=port,
            ssl_certfile=bundle.name,
            ssl_keyfile_password=password,
            http="h11",
            ws="none",
            lifespan="off",
            proxy_headers=False,
            server_header=False,
            access_log=False,
            log_config=None,
            log_level="critical",
            limit_concurrency=4,
            timeout_keep_alive=2,
        )
        config.load()
        config.ssl.minimum_version = ssl.TLSVersion.TLSv1_2
        config.ssl_keyfile_password = None

    pairing = {"url": f"https://{authority}{_PATH}", "pin": pin, "token": token}
    return uvicorn.Server(config), pairing


def serve(
    host: str,
    port: int | None,
    accept: Callable[[dict], None],
    *,
    before_pairing: Callable[[], None] | None = None,
) -> None:
    """Serve until Ctrl+C. Only an interactive terminal may display pairing details."""
    if not _private(host):
        raise ValueError("Choose this computer's private IPv4 address on your Wi-Fi network.")
    if port is not None and not 1024 <= port <= 65535:
        raise ValueError("Choose a port from 1024 to 65535.")
    if not sys.stdout.isatty():
        raise ValueError("Run in an interactive terminal. Keep the pairing code private.")

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, 8787 if port is None else port))
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            if port is not None:
                raise ValueError(
                    "This port is in use. Omit --port to choose an available one."
                ) from None
            # Leave the other service alone. The pairing URL contains the actual port.
            sock.bind((host, 0))
        if before_pairing is not None:
            before_pairing()
        server, pairing = _server(host, sock.getsockname()[1], accept)
        text = json.dumps(pairing, separators=(",", ":"))
        qr = qrcode.QRCode()
        qr.add_data(text)
        print("Scan in HealthRelay or paste the line below. Keep both private.")
        qr.print_ascii(tty=True)
        print(text)
        print(
            "Press Ctrl+C to stop. Pair again after restarting or after 30 days.",
            flush=True,
        )
        server.run(sockets=[sock])
