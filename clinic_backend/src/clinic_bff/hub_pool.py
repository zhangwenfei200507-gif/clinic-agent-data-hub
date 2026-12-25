"""诊所应用的 HTTP/1.1 连接池。仅复用连接，HTTPX 仍逐请求管理用户身份与 Cookie。"""
import atexit
import ssl
from contextlib import contextmanager
from functools import lru_cache

import httpx
import urllib3
from urllib3 import exceptions as errors


@contextmanager
def _map_errors(request):
    try:
        yield
    except errors.EmptyPoolError as exc:
        raise httpx.PoolTimeout("中台连接池等待超时", request=request) from exc
    except errors.ReadTimeoutError as exc:
        raise httpx.ReadTimeout("中台响应超时", request=request) from exc
    except errors.NewConnectionError as exc:
        raise httpx.ConnectError("中台无法连接", request=request) from exc
    except errors.ConnectTimeoutError as exc:
        raise httpx.ConnectTimeout("中台连接超时", request=request) from exc
    except (errors.HTTPError, OSError) as exc:
        raise httpx.TransportError("中台传输失败", request=request) from exc


class _Stream(httpx.SyncByteStream):
    def __init__(self, raw, request):
        self.raw = raw
        self.request = request

    def __iter__(self):
        with _map_errors(self.request):
            # read1 返回当前可用数据，不等待 SSE 填满缓冲区。解压由 HTTPX 负责。
            while data := self.raw.read1(65536, decode_content=False):
                yield data

    def close(self):
        self.raw.close()
        self.raw.release_conn()


class _Transport(httpx.BaseTransport):
    def __init__(self, pool):
        self.pool = pool

    def handle_request(self, request):
        timeout = request.extensions.get("timeout", {})
        with _map_errors(request):
            raw = self.pool.request(
                request.method, str(request.url), body=request.read(),
                headers=urllib3.HTTPHeaderDict(request.headers.multi_items()),
                retries=False, redirect=False, preload_content=False, decode_content=False,
                pool_timeout=timeout.get("pool"),
                timeout=urllib3.Timeout(connect=timeout.get("connect"), read=timeout.get("read")),
            )
        return httpx.Response(raw.status, headers=list(raw.headers.items()), stream=_Stream(raw, request))


class HubPool:
    def __init__(self, size=48, ca_file=None):
        context = ssl.create_default_context(cafile=ca_file or None)
        self.pool = urllib3.PoolManager(
            num_pools=1, maxsize=size, block=True, ssl_context=context, cert_reqs="CERT_REQUIRED",
        )

    def borrow(self):
        return _Transport(self.pool)

    def close(self):
        self.pool.clear()


@lru_cache(maxsize=4)
def hub_pool(url, ca_file):
    pool = HubPool(ca_file=ca_file)
    atexit.register(pool.close)
    return pool
