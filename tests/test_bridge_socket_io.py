"""A disconnected client must not terminate an embedding GUI with SIGPIPE."""
import signal
import socket
import subprocess
import sys

import pytest
from mcpfreecad.freecad.bridge_socket_io import ResponseWriter


def test_response_writer_transmits_bytes_and_preserves_descriptor():
    sender,receiver=socket.socketpair()
    try:
        writer=ResponseWriter(sender)
        assert writer.writable() and writer.fileno()==sender.fileno()
        assert writer.write(memoryview(b'HTTP payload'))==12
        assert receiver.recv(64)==b'HTTP payload'
        writer.close()
        with pytest.raises(ValueError):writer.write(b'closed')
    finally:
        sender.close();receiver.close()


@pytest.mark.skipif(not hasattr(signal,'SIGPIPE') or not (hasattr(socket,'MSG_NOSIGNAL') or hasattr(socket,'SO_NOSIGPIPE')),reason='Platform has no per-socket SIGPIPE contract')
def test_actual_default_sigpipe_process_survives_closed_client():
    program='''import signal,socket
from mcpfreecad.freecad.bridge_socket_io import ResponseWriter
signal.signal(signal.SIGPIPE,signal.SIG_DFL)
sender,receiver=socket.socketpair()
writer=ResponseWriter(sender)
receiver.close()
try:
 writer.write(b'response after disconnect')
except (BrokenPipeError,ConnectionResetError):
 sender.close()
else:
 raise AssertionError('Disconnected socket accepted output')
'''
    result=subprocess.run([sys.executable,'-c',program],capture_output=True,timeout=10)
    assert result.returncode==0,result.stderr.decode(errors='replace')
    # Establish that the subprocess really retains the embedding application's
    # default signal policy; a plain socket write must terminate this control.
    control=program.replace('writer=ResponseWriter(sender)','writer=sender').replace('writer.write(', 'writer.sendall(')
    result=subprocess.run([sys.executable,'-c',control],capture_output=True,timeout=10)
    assert result.returncode==-signal.SIGPIPE
