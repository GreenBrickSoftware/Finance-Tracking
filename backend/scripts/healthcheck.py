"""Docker container healthcheck script for the Finance Tracking backend."""

import sys
import urllib.error
import urllib.request

HEALTH_URL = "http://127.0.0.1:8000/health"
TIMEOUT_SECONDS = 3


def main() -> int:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=TIMEOUT_SECONDS) as resp:
            return 0 if resp.status == 200 else 1
    except (urllib.error.HTTPError, urllib.error.URLError, Exception):
        return 1


if __name__ == "__main__":
    sys.exit(main())
