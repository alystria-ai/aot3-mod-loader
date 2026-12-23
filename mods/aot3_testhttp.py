"""Small HTTP pieces the tests of all mods share: a fake JSON service on a free port, a server that ends with its test, one request. Tests only."""
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class JsonHandler(BaseHTTPRequestHandler):
    """A fake service writes its do_GET and do_POST with these two."""

    def log_message(self, *a):
        pass

    def raw(self):
        """The bytes that came with the request."""
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def reply(self, status, obj, headers=None):
        """Answers with an object as JSON, a text or bytes."""
        plain = isinstance(obj, (str, bytes))
        data = (obj.encode() if isinstance(obj, str) else obj) if plain else json.dumps(obj).encode()
        self.send_response(status)
        for k, v in {"Content-Type": "text/plain" if plain else "application/json", "Content-Length": str(len(data)), **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    """A server that runs from the moment it is made, on a free port."""
    daemon_threads = True

    def __init__(self, handler):
        super().__init__(("127.0.0.1", 0), handler)
        self.port = self.server_address[1]
        self.address = "http://127.0.0.1:%d" % self.port
        run(self)

    def stop(self):
        self.shutdown()
        self.server_close()


def run(server):
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()


def serve(test, server):
    """Runs a server until the end of the test (of the class, when test is one). server: one that is made, or a handler class. Returns it."""
    if isinstance(server, type):
        server = Server(server)
    else:
        run(server)
    clean = test.addClassCleanup if isinstance(test, type) else test.addCleanup
    clean(server.server_close)
    clean(server.shutdown)
    return server


def request(port, method, path, body=None, headers=None, raw=None, timeout=20):
    """(status, answer, response). body goes out as JSON, raw as it is. The answer is the JSON object, or the bytes when it is not JSON."""
    head = {"Content-Type": "application/json"} if body is not None else {}
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(method, path, json.dumps(body).encode() if body is not None else raw, {**head, **(headers or {})})
        r = c.getresponse()
        data = r.read()
    finally:
        c.close()
    try:
        return r.status, json.loads(data or b"{}"), r
    except ValueError:
        return r.status, data, r
