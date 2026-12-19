"""A single-threaded server built directly on non-blocking sockets and `selectors`.

One thread serves every client. The operating system (epoll on Linux) reports which
sockets are ready, so the thread never waits for one client while another needs it.
"""

import contextlib
import selectors
import socket
import time

from miniredis.commands import Context
from miniredis.session import Session

BACKLOG = 512  # connections the kernel may queue while we are busy
RECV_SIZE = 64 * 1024
MAX_PENDING_OUTPUT = 1024 * 1024
SWEEP_INTERVAL = 0.1  # seconds between active expiry runs
SWEEP_LIMIT = 1000  # keys removed per run, so a sweep never blocks clients for long


def create_listener(host: str, port: int) -> socket.socket:
    """Open a TCP socket that is ready to accept connections. Port 0 means any free port."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        listener.listen(BACKLOG)
    except OSError:
        listener.close()
        raise
    return listener


class Connection:
    """One client's socket, its session, and the replies it hasn't received yet."""

    def __init__(self, sock: socket.socket, session: Session) -> None:
        self.sock = sock
        self.session = session
        self.output = bytearray()
        self.events = selectors.EVENT_READ  # what the selector is watching for


class SelectorServer:
    def __init__(self, listener: socket.socket, ctx: Context) -> None:
        self._listener = listener
        self._ctx = ctx
        self._stopping = False
        self._next_sweep = 0.0
        self._selector = selectors.DefaultSelector()
        # stop() writes to one end of this pair, which wakes select() on the other.
        self._wake_receiver, self._wake_sender = socket.socketpair()
        for sock in (listener, self._wake_receiver):
            sock.setblocking(False)
            self._selector.register(sock, selectors.EVENT_READ)

    def stop(self) -> None:
        """Ask run() to return. Safe to call from a signal handler or another thread."""
        self._stopping = True
        with contextlib.suppress(OSError):  # run() may already have closed it
            self._wake_sender.send(b"\0")

    def run(self) -> None:
        try:
            while not self._stopping:
                timeout = max(0.0, self._next_sweep - time.monotonic())
                for key, events in self._selector.select(timeout):
                    if isinstance(key.data, Connection):
                        self._serve(key.data, events)
                    elif key.fileobj is self._listener:
                        self._accept()
                self._sweep_if_due()
        finally:
            self._close_everything()

    def _accept(self) -> None:
        try:
            sock, _ = self._listener.accept()
        except OSError:
            return  # the client gave up first, or we are out of file descriptors
        sock.setblocking(False)
        # Send small replies at once instead of waiting to combine them (Nagle's algorithm).
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn = Connection(sock, Session(self._ctx))
        self._selector.register(sock, conn.events, conn)

    def _serve(self, conn: Connection, events: int) -> None:
        try:
            if events & selectors.EVENT_READ:
                self._read(conn)
            if conn.output:
                self._write(conn)
        except OSError:  # includes ConnectionResetError and BrokenPipeError
            self._close(conn)
            return
        if conn.session.closing and not conn.output:
            self._close(conn)
        else:
            self._watch(conn)

    def _read(self, conn: Connection) -> None:
        try:
            data = conn.sock.recv(RECV_SIZE)
        except BlockingIOError:
            return
        if data:
            conn.output += conn.session.receive(data)
        else:
            conn.session.closing = True  # an empty read means the client has finished

    def _write(self, conn: Connection) -> None:
        # send() may accept only part of the data. The rest waits for EVENT_WRITE.
        with contextlib.suppress(BlockingIOError):
            sent = conn.sock.send(conn.output)
            del conn.output[:sent]

    def _watch(self, conn: Connection) -> None:
        """Choose which events matter for this client now."""
        events = 0
        if conn.output:
            events |= selectors.EVENT_WRITE
        # Stop reading from a client that doesn't collect its replies, or they would
        # fill our memory.
        if not conn.session.closing and len(conn.output) < MAX_PENDING_OUTPUT:
            events |= selectors.EVENT_READ
        if events != conn.events:
            self._selector.modify(conn.sock, events, conn)
            conn.events = events

    def _sweep_if_due(self) -> None:
        now = time.monotonic()
        if now < self._next_sweep:
            return
        removed = self._ctx.store.remove_expired(SWEEP_LIMIT)
        # A full batch suggests there are more, so go again after serving clients.
        self._next_sweep = now if removed == SWEEP_LIMIT else now + SWEEP_INTERVAL

    def _close(self, conn: Connection) -> None:
        self._selector.unregister(conn.sock)
        conn.sock.close()

    def _close_everything(self) -> None:
        for key in list(self._selector.get_map().values()):
            if isinstance(key.data, Connection):
                self._close(key.data)
        self._selector.close()
        self._listener.close()
        self._wake_receiver.close()
        self._wake_sender.close()
