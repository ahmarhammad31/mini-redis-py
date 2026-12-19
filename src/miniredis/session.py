"""The conversation with one client, with no networking in it.

Both servers pass received bytes in and send the returned bytes out, so the protocol
and command logic is written once and only the I/O differs.
"""

from miniredis.commands import Context, execute
from miniredis.resp import ErrorReply, ProtocolError, RequestParser, encode


class Session:
    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx
        self._parser = RequestParser()
        self.closing = False  # when True: send what's left, then close the connection

    def receive(self, data: bytes) -> bytes:
        """Run every complete command in the data and return all the replies together."""
        replies = bytearray()
        self._parser.feed(data)
        try:
            while not self.closing:
                request = self._parser.next_command()
                if request is None:
                    break
                replies += encode(execute(self._ctx, request))
                self.closing = request[0].upper() == b"QUIT"
        except ProtocolError as error:
            # We no longer know where the next command starts, so we have to hang up.
            replies += encode(ErrorReply(f"ERR Protocol error: {error}"))
            self.closing = True
        return bytes(replies)
