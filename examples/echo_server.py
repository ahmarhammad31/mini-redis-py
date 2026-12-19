"""Phase 1: the simplest useful TCP server. It handles one client at a time.

Run it with `python examples/echo_server.py`, then `nc localhost 6380` in another
terminal. Open a second nc: it connects but gets no reply until the first one quits,
because this single thread is blocked in recv(). src/miniredis/server.py fixes that.
"""

import socket

from miniredis.server import create_listener


def handle_client(conn: socket.socket) -> None:
    while data := conn.recv(4096):  # b"" means the client closed the connection
        conn.sendall(data)


def serve_forever(listener: socket.socket) -> None:
    while True:
        conn, address = listener.accept()
        print(f"connected: {address}")
        with conn:  # closes the socket even if handle_client raises
            try:
                handle_client(conn)
            except ConnectionError as error:
                print(f"connection lost: {error}")


if __name__ == "__main__":
    with create_listener("127.0.0.1", 6380) as server_socket:
        try:
            serve_forever(server_socket)
        except KeyboardInterrupt:
            print("stopped")
