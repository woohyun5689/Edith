"""Private subprocess entry point for the persistent REPL tool."""

from __future__ import annotations

import builtins
import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

_REMOVED_BUILTINS = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "breakpoint",
    "exit",
    "quit",
    "input",
}

_SAFE_IMPORT_MODULES = frozenset(
    {
        "math",
        "cmath",
        "decimal",
        "fractions",
        "random",
        "statistics",
        "itertools",
        "functools",
        "operator",
        "collections",
        "string",
        "re",
        "textwrap",
        "datetime",
        "time",
        "calendar",
        "json",
        "csv",
        "copy",
        "dataclasses",
        "enum",
        "typing",
        "heapq",
        "bisect",
        "array",
        "pprint",
        "abc",
        "numbers",
    }
)


def _safe_import(name: str, *args: Any, **kwargs: Any) -> Any:
    if name.split(".")[0] not in _SAFE_IMPORT_MODULES:
        raise ImportError(
            f"Import of '{name}' is not allowed. "
            f"Allowed modules: {', '.join(sorted(_SAFE_IMPORT_MODULES))}"
        )
    return builtins.__import__(name, *args, **kwargs)


class _OutputBuffer(io.StringIO):
    def __init__(self, limit: int) -> None:
        super().__init__()
        self._remaining = limit

    def write(self, text: str) -> int:
        self._remaining -= super().write(text[: self._remaining])
        return len(text)


def _run_worker() -> None:
    limit = max(0, int(sys.argv[1]) + 1)
    safe = {k: v for k, v in vars(builtins).items() if k not in _REMOVED_BUILTINS}
    safe["__import__"] = _safe_import
    namespace = {"__builtins__": safe}
    protocol = sys.stdout.buffer
    for request in sys.stdin.buffer:
        code = json.loads(request)
        stdout = _OutputBuffer(limit)
        stderr = _OutputBuffer(limit)
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                try:
                    compiled = compile(code, "<repl>", "eval")
                except SyntaxError:
                    exec(compile(code, "<repl>", "exec"), namespace)  # noqa: S102
                else:
                    value = eval(compiled, namespace)  # noqa: S307
                    if value is not None:
                        print(repr(value))  # noqa: T201
            output = stdout.getvalue()
            error_output = stderr.getvalue()
            if error_output:
                output += ("\n" if output else "") + error_output
            success = True
        except Exception as exc:
            output = f"{type(exc).__name__}: {exc}"
            success = False
        protocol.write(json.dumps([output[:limit], success]).encode("ascii") + b"\n")
        protocol.flush()


if __name__ == "__main__":
    _run_worker()
