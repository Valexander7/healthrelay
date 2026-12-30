#!/bin/bash
# Run with a Mac SDK and the repository's Python environment activated.
set -euo pipefail
cd "$(dirname "$0")/../.."
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
plutil -lint ios/HealthRelay.xcodeproj/project.pbxproj ios/HealthRelay/*.plist ios/HealthRelay/*.entitlements
swiftc -D RELAY_TEST -swift-version 5 -target "$(uname -m)-apple-macos14.0" \
  ios/HealthRelay/HealthReader.swift ios/HealthRelay/Pairing.swift ios/Tests/Contract.swift \
  -o "$temp/contract"
python3 - "$temp" "${1:-}" <<'PY'
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from healthrelay.receiver import _identity
from healthrelay.store import accept_phone

directory = Path(sys.argv[1])
bundle, pin = _identity("192.168.3.50", secrets.token_urlsafe())
certificate = x509.load_pem_x509_certificate(bundle)
leaf = directory / "leaf.der"
leaf.write_bytes(certificate.public_bytes(Encoding.DER))
command = [directory / "contract", leaf, pin]
if sys.argv[2] == "--https":
    from tests.test_receiver import _running

    received = []
    with _running(received.append) as (port, pairing, _):
        pairing["port"] = str(port)
        encoded = subprocess.check_output(
            command, input=json.dumps(pairing).encode(), timeout=45,
            env={**os.environ, "TEST_UPLOAD": "1"},
        )
    assert received == [json.loads(encoded)]
    print("Swift HTTPS upload accepted exactly once. Invalid credentials and certificate refused.")
else:
    encoded = subprocess.check_output(command)
assert accept_phone(directory / "scratch", json.loads(encoded)) == 7
print("Swift pairing, leaf trust, serialization and Python import passed.")
PY
