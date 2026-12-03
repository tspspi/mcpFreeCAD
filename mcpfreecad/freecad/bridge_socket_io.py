"""Socket responses that preserve an embedding application's signal policy."""
import io
import socket


def prepare_socket(connection):
    # Some embedding applications retain the default SIGPIPE disposition.
    # Keep protection local to this connection rather than changing the GUI's
    # process-wide signal handlers. Platforms with MSG_NOSIGNAL use send flags.
    option = getattr(socket, 'SO_NOSIGPIPE', None)
    if option is not None:
        connection.setsockopt(socket.SOL_SOCKET, option, 1)


def send_bytes(connection, data):
    flag = getattr(socket, 'MSG_NOSIGNAL', 0)
    if flag:
        connection.sendall(data, flag)
    else:
        connection.sendall(data)


class ResponseWriter(io.BufferedIOBase):
    """Unbuffered HTTP output, raising ordinary errors after a disconnect."""

    def __init__(self, connection):
        super().__init__()
        self._connection = connection
        prepare_socket(connection)

    def writable(self):
        return True

    def write(self, data):
        self._checkClosed()
        send_bytes(self._connection, data)
        with memoryview(data) as view:
            return view.nbytes

    def fileno(self):
        return self._connection.fileno()
