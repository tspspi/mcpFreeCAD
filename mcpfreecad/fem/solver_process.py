"""Bounded external solver processes on POSIX hosts."""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import signal
import subprocess
from time import monotonic

from .quantities import ContractError


@dataclass(frozen=True)
class RunLimits:
    timeout_seconds: int = 120
    memory_mib: int = 512
    file_mib: int = 128

    def __post_init__(self):
        for value in (self.timeout_seconds, self.memory_mib, self.file_mib):
            if type(value) is not int or value <= 0:
                raise ContractError('Solver resource limits must be positive integers.')


def _terminate(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return process.wait()
    try:
        return process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return process.wait()


def run_process(command, directory, limits, *, cancelled=None):
    """Run a backend in its own process group and return status and diagnostics."""
    if os.name != 'posix':
        raise ContractError('The bounded solver launcher requires a POSIX host.')
    python = shutil.which('python3')
    executable = shutil.which(os.fspath(command[0]))
    if python is None or executable is None:
        raise ContractError('The solver or resource-limiting interpreter is unavailable.')
    wrapper = Path(__file__).with_name('solver_worker.py')
    args = [str(Path(python).resolve()), '-I', str(wrapper.resolve()), str(limits.memory_mib),
            str(limits.file_mib), str(Path(executable).resolve()), *command[1:]]
    directory = Path(directory)
    if cancelled is not None and cancelled():
        return {'status': 'cancelled', 'exit_code': None, 'elapsed_seconds': 0.0, 'reason': 'cancelled'}
    start = monotonic()
    status = 'completed'
    reason = None
    with (directory / 'solver.log').open('wb') as log:
        process = subprocess.Popen(args, cwd=directory, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            while process.poll() is None:
                if cancelled is not None and cancelled():
                    status = 'cancelled'
                    reason = 'cancelled'
                    _terminate(process)
                    break
                remaining = limits.timeout_seconds - (monotonic() - start)
                if remaining <= 0:
                    status = 'failed'
                    reason = 'timeout'
                    _terminate(process)
                    break
                try:
                    process.wait(timeout=min(.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                _terminate(process)
    if status == 'completed' and process.returncode != 0:
        status = 'failed'
        reason = 'nonzero_exit'
    return {'status': status, 'exit_code': process.returncode,
            'elapsed_seconds': monotonic() - start, 'reason': reason}
