"""Release render resources before deleting files (including on Windows)."""
import subprocess
import time
from contextlib import suppress


def stop_process(proc):
    if proc.poll() is None:
        with suppress(OSError):
            proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            with suppress(OSError):
                proc.kill()
            proc.wait()


def close_pipes(proc):
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            with suppress(OSError):
                stream.close()


def cleanup(remove):
    """Transient file locks should never replace the job's original outcome."""
    for attempt in range(5):
        try:
            remove()
            return
        except PermissionError:
            if attempt < 4:
                time.sleep(.05 * (attempt + 1))
        except OSError:
            return
