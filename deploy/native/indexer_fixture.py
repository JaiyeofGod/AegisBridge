"""Synthetic CI-only HTTPS indexer. Not a Wazuh server or production component."""
import base64
from datetime import datetime, UTC, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import ssl
import sys

stamp = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=10)
ms = int(stamp.timestamp() * 1000)
row = {"sort": [ms, "native-ci-alert"], "_source": {
    "id": "native-ci-alert", "timestamp": stamp.isoformat(),
    "rule": {"description": "Synthetic native HTTPS smoke"},
    "agent": {"id": "000", "name": "ci-only"}}}


class Handler(BaseHTTPRequestHandler):
    reader = "ci-reader"
    password = "disposable-only"

    def authorized(self):
        return self.headers.get("Authorization") == "Basic " + base64.b64encode(
            (self.reader + ":" + self.password).encode()).decode()

    def respond(self, data, status=200):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not self.authorized():
            self.respond({}, 403)
        elif self.path == "/_plugins/_security/authinfo":
            self.respond({"user_name": self.reader, "roles": [self.reader]})
        else:
            self.respond({}, 403)

    def do_POST(self):
        if not self.authorized():
            self.send_error(403)
            return
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 100000:
            self.send_error(400)
            return
        body = json.loads(self.rfile.read(size))
        if body == {"size": 0} and self.path in (
            "/wazuh-alerts*/_search", "/wazuh-monitoring-*/_search", "/wazuh-states-vulnerabilities*/_search"
        ):
            self.respond({"hits": {"total": 1, "hits": []}})
            return
        if not self.path.startswith("/wazuh-alerts"):
            self.send_error(404)
            return
        window = body["query"]["range"]["timestamp"]
        lower, upper = (int(datetime.fromisoformat(window[key]).timestamp() * 1000)
                        for key in ("gte", "lte"))
        hits = [row] if lower <= ms <= upper and row["sort"] > body.get("search_after", [-1, ""]) else []
        data = json.dumps({"_shards": {"failed": 0}, "timed_out": False,
                           "hits": {"hits": hits, "total": len(hits)}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[3] == "relay":
        Handler.reader = "aegis_native_" + "a" * 24
        Handler.password = "disposable-reader-only"
    server = HTTPServer(("127.0.0.1", 9200), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(sys.argv[1], sys.argv[2])
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
