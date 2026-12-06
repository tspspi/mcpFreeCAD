import os
import shutil
import sys
from time import monotonic

import pytest

from mcpfreecad.fem.solver_process import RunLimits, run_process


@pytest.mark.skipif(os.name != 'posix' or not shutil.which('python3'), reason='POSIX worker required')
def test_solver_process_timeout_and_cancel(tmp_path):
    command = [sys.executable, '-c', 'import time; time.sleep(30)']
    result = run_process(command, tmp_path, RunLimits(timeout_seconds=1))
    assert result['status'] == 'failed' and result['reason'] == 'timeout'
    start = monotonic()
    result = run_process(command, tmp_path, RunLimits(), cancelled=lambda: monotonic()-start > .2)
    assert result['status'] == 'cancelled'
    assert result['elapsed_seconds'] < 3


@pytest.mark.skipif(os.name != 'posix' or not shutil.which('python3'), reason='POSIX worker required')
def test_solver_process_uses_file_limit(tmp_path):
    command = [sys.executable, '-c', 'import resource; print(resource.getrlimit(resource.RLIMIT_FSIZE)[0])']
    result = run_process(command, tmp_path, RunLimits(file_mib=2))
    assert result['status'] == 'completed'
    assert (tmp_path / 'solver.log').read_text().strip() == str(2 * 1024 * 1024)
