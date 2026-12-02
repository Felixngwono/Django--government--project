import hmac
import os
import socket
import time

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def db_probe(request):
    expected = os.environ.get("DB_PROBE_TOKEN", "")
    supplied = request.headers.get("X-DB-Probe-Token", "")

    if not expected or not hmac.compare_digest(supplied, expected):
        return JsonResponse({"error": "Not found"}, status=404)

    database = settings.DATABASES["default"]
    host = database.get("HOST")
    port = int(database.get("PORT") or 4000)

    result = {
        "dns": "NOT_TESTED",
        "tcp": "NOT_TESTED",
        "host_configured": bool(host),
        "port": port,
    }

    try:
        if not host:
            raise ValueError("Database host is not configured")

        addresses = socket.getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
        result["dns"] = "SUCCESS"
        result["resolved_address_count"] = len(addresses)

        started = time.monotonic()

        with socket.create_connection((host, port), timeout=8):
            result["tcp"] = "SUCCESS"

        result["connection_time_seconds"] = round(
            time.monotonic() - started, 2
        )

    except socket.gaierror:
        result["dns"] = "FAILED"
        result["error"] = "DNS resolution failed"

    except (socket.timeout, TimeoutError):
        result["tcp"] = "TIMEOUT"
        result["error"] = "TCP connection timed out"

    except Exception as exc:
        result["error"] = type(exc).__name__

    status = 200 if result["tcp"] == "SUCCESS" else 502
    return JsonResponse(result, status=status)
