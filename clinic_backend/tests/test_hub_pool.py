from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from clinic_bff.hub_pool import HubPool


def test_hold_lease_until_stream_closed_and_return_on_error():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            calls.append((self.path, self.client_address, self.headers.get("Cookie")))
            if self.path == "/error":
                self.close_connection = True
                return
            self.send_response(200)
            self.send_header("Set-Cookie", "x=test")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"OK")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        pool = HubPool(1)
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with httpx.Client(transport=pool.borrow(), timeout=httpx.Timeout(2, pool=0.02)) as first:
                with first.stream("GET", base + "/one") as response:
                    with pytest.raises(httpx.PoolTimeout):
                        first.get(base + "/two")
                    assert response.read() == b"OK"
            with httpx.Client(transport=pool.borrow(), timeout=2) as second:
                assert second.get(base + "/reuse").text == "OK"
                assert calls[0][1] == calls[1][1]
                assert calls[1][2] is None
                with pytest.raises(httpx.TransportError):
                    second.get(base + "/error")
                assert second.get(base + "/three").text == "OK"
            assert [r[0] for r in calls] == ["/one", "/reuse", "/error", "/three"]
        finally:
            pool.close()
            server.shutdown()
            thread.join()
