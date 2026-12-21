"""Shared CLI output capture helper for the homelab tests."""

import contextlib
import io


def capture_cli_run(cli_entrypoint, arguments):
    """Run a CLI entrypoint with captured output and return exit code, stdout and stderr."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        exit_code = cli_entrypoint(arguments)
    return exit_code, stdout.getvalue(), stderr.getvalue()
