import json
import os
import socket
import time
from http.server import BaseHTTPRequestHandler


class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        host = os.environ.get("DB_HOST", "")
        port = int(os.environ.get("DB_PORT", "4000"))

        result = {
            "dns": "NOT_TESTED",
            "tcp": "NOT_TESTED",
        }

        try:
            if not host:
                raise ValueError("DB_HOST is not configured")

            addresses = socket.getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
            result["dns"] = "SUCCESS"
            result["resolved_addresses"] = len(addresses)

            start = time.monotonic()

            with socket.create_connection(
                (host, port), timeout=8
            ):
                result["tcp"] = "SUCCESS"

            result["connection_time_seconds"] = round(
                time.monotonic() - start, 2
            )

        except socket.gaierror:
            result["dns"] = "FAILED"
            result["error"] = "DNS resolution failed"

        except (socket.timeout, TimeoutError):
            result["tcp"] = "TIMEOUT"
            result["error"] = "TCP connection timed out"

        except Exception as exc:
            result["error"] = str(exc)

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def log_message(self, format, *args):
        pass
