"""The same server written with asyncio, to compare with server.py.

asyncio runs the event loop and the buffers, so each client is ordinary top-to-bottom
code. Every `await` is a point where other clients get a turn.
"""

import asyncio
import contextlib
import socket

from miniredis.commands import Context
from miniredis.server import RECV_SIZE, SWEEP_INTERVAL, SWEEP_LIMIT
from miniredis.session import Session


class AsyncioServer:
    def __init__(self, listener: socket.socket, ctx: Context) -> None:
        self._listener = listener
        self._ctx = ctx
        self._stopping = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stopped = asyncio.Event()

    def stop(self) -> None:
        """Ask run() to return. Safe to call from a signal handler or another thread."""
        self._stopping = True
        if self._loop is not None:
            with contextlib.suppress(RuntimeError):  # the loop may already be closed
                self._loop.call_soon_threadsafe(self._stopped.set)

    def run(self) -> None:
        asyncio.run(self._main())

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        if self._stopping:  # stop() was called before the loop existed
            self._stopped.set()
        server = await asyncio.start_server(self._handle, sock=self._listener)
        sweeper = asyncio.create_task(self._sweep_forever())
        try:
            await self._stopped.wait()
        finally:
            sweeper.cancel()
            server.close()  # asyncio.run() then cancels the clients' tasks

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session = Session(self._ctx)
        try:
            while not session.closing:
                data = await reader.read(RECV_SIZE)
                if not data:
                    break
                writer.write(session.receive(data))
                await writer.drain()  # pauses here if the client reads too slowly
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def _sweep_forever(self) -> None:
        while True:
            removed = self._ctx.store.remove_expired(SWEEP_LIMIT)
            await asyncio.sleep(0 if removed == SWEEP_LIMIT else SWEEP_INTERVAL)
