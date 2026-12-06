import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from omnishell import local_http


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class TestLocalHttp(unittest.TestCase):
    def test_ignores_the_proxy_of_the_environment(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        # A proxy that is not listening: a request that followed it would fail.
        env = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
        with mock.patch.dict(os.environ, env):
            with local_http.urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=3) as response:
                self.assertEqual(response.read(), b"ok")


if __name__ == "__main__":
    unittest.main()
