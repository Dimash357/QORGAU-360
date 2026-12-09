#!/usr/bin/env python3
"""Minimal QORGAU 360 device client (standard library only).

Sends telemetry or a heartbeat the same way an ESP32 does. Use it to test a
device key or to stand in for hardware:

    export QORGAU_URL=http://127.0.0.1:8000
    export QORGAU_DEVICE_KEY=<key id>.<secret>      # shown once in the admin
    python examples/iot_client.py heartbeat --battery 90
    python examples/iot_client.py send vibration 0.02
    python examples/iot_client.py loop vibration --interval 10   # steady low readings

The key is read from the environment, never from the command line, so it does
not end up in shell history. Use HTTPS for anything except a local test.
"""

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request

NORMAL = {"vibration": (0.0, 0.02), "smoke": (0.0, 0.5), "temperature": (21.0, 25.0), "button": (0.0, 0.0)}


def post(path: str, payload: dict) -> tuple[int, dict]:
    url = os.environ.get("QORGAU_URL", "http://127.0.0.1:8000").rstrip("/") + path
    if not url.startswith(("http://", "https://")):
        sys.exit("QORGAU_URL must start with http:// or https://")
    key = os.environ.get("QORGAU_DEVICE_KEY", "")
    if not key:
        sys.exit("Set QORGAU_DEVICE_KEY (the key shown once when the device was created).")
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Device {key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # nosec B310 - scheme checked above
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    hb = sub.add_parser("heartbeat")
    hb.add_argument("--battery", type=int)
    send = sub.add_parser("send")
    send.add_argument("metric", choices=sorted(NORMAL))
    send.add_argument("value", type=float)
    send.add_argument("--battery", type=int)
    loop = sub.add_parser("loop")
    loop.add_argument("metric", choices=sorted(NORMAL))
    loop.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args()

    if args.command == "heartbeat":
        payload = {} if args.battery is None else {"battery": args.battery}
        print(*post("/api/iot/v1/heartbeat", payload))
    elif args.command == "send":
        payload = {"readings": [{"metric": args.metric, "value": args.value}]}
        if args.battery is not None:
            payload["battery"] = args.battery
        print(*post("/api/iot/v1/telemetry", payload))
    else:
        low, high = NORMAL[args.metric]
        while True:
            value = round(random.uniform(low, high), 3)  # nosec B311 - test data, not security
            print(value, *post("/api/iot/v1/telemetry", {"readings": [{"metric": args.metric, "value": value}]}))
            time.sleep(max(args.interval, 1.0))


if __name__ == "__main__":
    main()
