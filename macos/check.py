"""Local bridge for the HealthRelay menu. No receiver, server or force-renew action."""

import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    # The app runs with -I -S -B. Only add the app's own signed resources.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from healthrelay import signing
from healthrelay.locations import default_dir


def check(root, *, read_only=False):
    # Only these fields cross the process boundary. Never forward device output or identifiers.
    try:
        result = signing.signing(root, "status" if read_only else "if-due")
    except signing.RenewalBusy:
        return {"status": "busy"}
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
        status = "away" if isinstance(exc, signing.DeviceUnavailable) else "attention"
        # Retain the last verified expiry on an offline launch, even after restarting the Mac.
        if not read_only:
            saved = check(root, read_only=True)
            if saved["status"] == "enabled":
                return {**saved, "status": status}
        return {"status": status}
    if result["status"] == "disabled":
        return {"status": "disabled"}
    return {
        "status": result["status"],
        "expiry": result["verified_expiry"],
        "window": signing.WINDOW,
    }


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] not in (["check"], ["status"]):
        sys.exit(2)
    print(json.dumps(check(default_dir(), read_only=sys.argv[1] == "status")))
