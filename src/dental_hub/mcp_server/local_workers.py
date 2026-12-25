"""Windows 本机多进程网关。父进程仅移交 TCP 套接字，不读取或重放 HTTP 请求。"""
import argparse
import asyncio
from multiprocessing import get_context
import os
import socket
import sys
import time

import uvicorn


async def _receive(server, pipe):
    loop = asyncio.get_running_loop()

    def protocol():
        return server.config.http_protocol_class(
            config=server.config, server_state=server.server_state,
            app_state=server.lifespan.state, _loop=loop,
        )

    try:
        while not server.should_exit:
            if not await asyncio.to_thread(pipe.poll, 0.5):
                continue
            sock = socket.fromshare(pipe.recv_bytes())
            try:
                sock.setblocking(False)
                await loop.connect_accepted_socket(protocol, sock)
            except OSError:
                sock.close()
    except EOFError:
        pass
    finally:
        server.should_exit = True


async def _serve(pipe, ready):
    config = uvicorn.Config(
        "dental_hub.mcp_server.app:app", log_level="error", access_log=False,
        timeout_keep_alive=60,
    )
    server = uvicorn.Server(config)
    # 空列表让 Uvicorn 管理应用生命周期和连接关闭，监听端口由父进程独占。
    task = asyncio.create_task(server.serve(sockets=[]))
    while not server.started and not task.done():
        await asyncio.sleep(0.01)
    if task.done():
        await task
        return
    ready.set()
    receiver = asyncio.create_task(_receive(server, pipe))
    try:
        await task
    finally:
        server.should_exit = True
        await receiver


def _worker(pipe, ready):
    with pipe:
        asyncio.run(_serve(pipe, ready))


def serve(port, workers):
    if sys.platform != "win32":
        raise RuntimeError("仅 Windows 本地演示使用此入口")
    os.environ["INCREMENTAL_SCHEDULER_ENABLED"] = "false"
    ctx = get_context("spawn")
    group = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", port))
            for _ in range(workers):
                reader, writer = ctx.Pipe(duplex=False)
                ready = ctx.Event()
                proc = ctx.Process(target=_worker, args=(reader, ready))
                proc.start()
                reader.close()
                group.append((proc, writer, ready))
            deadline = time.monotonic() + 24
            for proc, _, ready in group:
                if not ready.wait(max(0, deadline - time.monotonic())):
                    raise RuntimeError(f"网关进程 {proc.pid} 启动超时")
            listener.listen(socket.SOMAXCONN)
            listener.settimeout(0.5)
            index = 0
            while True:
                if any(not proc.is_alive() for proc, _, _ in group):
                    raise RuntimeError("网关子进程退出，停止接收连接")
                try:
                    client, _ = listener.accept()
                except TimeoutError:
                    continue
                with client:
                    proc, writer, _ = group[index]
                    writer.send_bytes(client.share(proc.pid))
                    index = (index + 1) % workers
    finally:
        for _, writer, _ in group:
            writer.close()
        for proc, _, _ in group:
            proc.join(5)
            if proc.is_alive():
                proc.terminate()
                proc.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 33))
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()
    serve(args.port, args.workers)
