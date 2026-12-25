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


def test_doctor_bridge_uses_hub_pool_with_cookie_isolation(monkeypatch):
    """验证员工桥 staff_call 复用 HubPool 底层连接且跨员工会话严格隔离 Cookie 与 CSRF 头。"""
    import json
    from types import SimpleNamespace
    from clinic_bff.auth import doctor_bridge
    from clinic_bff.hub_pool import hub_pool

    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            seen.append((self.client_address, self.headers.get("Cookie"), self.headers.get("X-CSRF-Token")))
            body = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        hub_pool.cache_clear()
        monkeypatch.setattr(
            doctor_bridge,
            "settings",
            lambda: SimpleNamespace(clinic_hub_url=base, clinic_hub_ca_file=None),
        )
        try:
            body1, _ = doctor_bridge.staff_call(
                {"cookies": {"hub_staff": "doc_a"}, "hub_csrf": "csrf_a"},
                "GET",
                "/auth/staff/session",
            )
            body2, _ = doctor_bridge.staff_call(
                {"cookies": {"hub_staff": "doc_b"}, "hub_csrf": "csrf_b"},
                "GET",
                "/auth/staff/session",
            )
            body3, _ = doctor_bridge.staff_call({}, "GET", "/auth/staff/demo-accounts")
            assert body1["ok"] and body2["ok"] and body3["ok"]
            assert seen[0][0] == seen[1][0] == seen[2][0], f"未复用底层连接: {seen}"
            assert seen[0][1] == "hub_staff=doc_a" and seen[0][2] == "csrf_a"
            assert seen[1][1] == "hub_staff=doc_b" and seen[1][2] == "csrf_b"
            assert seen[2][1] is None and seen[2][2] == ""
        finally:
            hub_pool(base, None).close()
            hub_pool.cache_clear()
            server.shutdown()
            thread.join()
