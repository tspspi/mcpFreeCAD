"""Set resource limits in an isolated process before replacing it with a solver."""

import os
import resource
import sys


def main():
    memory, file_size = (int(value) * 1024 * 1024 for value in sys.argv[1:3])
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_size, file_size))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    executable = sys.argv[3]
    os.execv(executable, sys.argv[3:])


if __name__ == '__main__':
    main()
