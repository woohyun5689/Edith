"""Persistent Python REPL tool — maintains state across calls within a session.

Unlike ``CodeInterpreterTool`` (which runs each snippet in a fresh subprocess),
this tool keeps variables, functions, and imports alive across invocations
within the same session.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
import weakref
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------

# Code screened here is also limited by the worker's builtins and import allowlist.
_BLOCKED_PATTERNS = [
    "os.system",
    "os.popen",
    "subprocess",
    "shutil.rmtree",
    "__import__",
    "open(",
    "ctypes",
    "socket",
    "http.client",
    "urllib",
]

# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


def _stop_worker(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()
    process.wait()
    if process.stdin is not None:
        process.stdin.close()
    if process.stdout is not None:
        process.stdout.close()


class _ReplWorker:
    def __init__(self, max_output: int) -> None:
        executable = sys.executable
        if os.name == "nt" and sys.prefix != sys.base_prefix:
            # The Windows venv launcher creates a second process. Use the real
            # interpreter so the process handle refers to the computation.
            executable = sys._base_executable
        worker_script = Path(__file__).with_name("_repl_worker.py")
        # The worker only uses the standard library. Skip application imports
        # and site startup hooks so cold starts fit even short timeouts.
        self.process = subprocess.Popen(
            [executable, "-I", "-S", "-B", str(worker_script), str(max_output)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        self.close = weakref.finalize(self, _stop_worker, self.process)

    def execute(self, code: str, timeout: float) -> tuple[str, bool]:
        result: Future[tuple[str, bool]] = Future()
        stdin, stdout = self.process.stdin, self.process.stdout
        assert stdin is not None and stdout is not None

        def exchange() -> None:
            try:
                stdin.write(json.dumps(code).encode("ascii") + b"\n")
                stdin.flush()
                reply = json.loads(stdout.readline())
                if (
                    not isinstance(reply, list)
                    or len(reply) != 2
                    or not isinstance(reply[0], str)
                    or not isinstance(reply[1], bool)
                ):
                    raise ValueError("Invalid REPL worker response")
                result.set_result((reply[0], reply[1]))
            except Exception as exc:
                result.set_exception(exc)

        thread = threading.Thread(target=exchange, daemon=True)
        thread.start()
        try:
            return result.result(timeout)
        except TimeoutError:
            self.close()
            thread.join()
            raise


@dataclass
class _ReplSession:
    session_id: str
    last_used: float = field(default_factory=time.time)
    execution_count: int = 0
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    worker: Optional[_ReplWorker] = None

    def close_worker(self) -> None:
        if self.worker is not None:
            self.worker.close()
            self.worker = None


# ---------------------------------------------------------------------------
# REPL Tool
# ---------------------------------------------------------------------------


@ToolRegistry.register("repl")
class ReplTool(BaseTool):
    """Persistent Python REPL with session management.

    Parameters
    ----------
    timeout:
        Maximum execution time in seconds per call.
    max_output:
        Maximum characters of captured output.
    max_sessions:
        Maximum concurrent sessions (LRU eviction).
    """

    tool_id = "repl"

    def __init__(
        self,
        timeout: int = 30,
        max_output: int = 10000,
        max_sessions: int = 16,
    ) -> None:
        self._timeout = timeout
        self._max_output = max_output
        self._max_sessions = max_sessions
        self._sessions: Dict[str, _ReplSession] = {}
        self._lock = threading.Lock()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="repl",
            description=(
                "Execute Python code in a persistent REPL session. "
                "Variables, functions, and imports persist across calls "
                "within the same session."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Python code to execute.",
                    },
                    "session_id": {
                        "type": "string",
                        "description": (
                            "Session ID for state persistence. "
                            "Omit to auto-create a new session."
                        ),
                    },
                    "reset": {
                        "type": "boolean",
                        "description": "Reset the session state before execution.",
                    },
                },
                "required": ["code"],
            },
            category="code",
            metadata={"structured_allow_object_text": True},
        )

    def execute(self, **params: Any) -> ToolResult:
        code = params.get("code", "")
        session_id = params.get("session_id")
        reset = params.get("reset", False)

        if not code or not code.strip():
            return ToolResult(
                tool_name="repl",
                content="No code provided.",
                success=False,
            )

        # Security pattern check
        for pattern in _BLOCKED_PATTERNS:
            if pattern in code:
                return ToolResult(
                    tool_name="repl",
                    content=f"Blocked: code contains prohibited pattern '{pattern}'",
                    success=False,
                )

        session = self._reserve_session(session_id)
        if session is None:
            return ToolResult(
                tool_name="repl",
                content="All REPL sessions are in use. Try again.",
                success=False,
            )
        try:
            with session.lock:
                if reset:
                    session.close_worker()
                    session.execution_count = 0
                output, success = self._exec_with_timeout(code, session)
                session.execution_count += 1
                execution_count = session.execution_count
        finally:
            with self._lock:
                session.last_used = time.time()
                session.calls -= 1

        # Truncate output
        if len(output) > self._max_output:
            output = output[: self._max_output] + "\n... (output truncated)"

        return ToolResult(
            tool_name="repl",
            content=output or "(no output)",
            success=success,
            metadata={
                "session_id": session.session_id,
                "execution_count": execution_count,
            },
        )

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

    def _reserve_session(self, session_id: Optional[str]) -> Optional[_ReplSession]:
        """Reserve a session so concurrent calls cannot evict it while it is in use."""
        with self._lock:
            sid = session_id or str(uuid.uuid4())
            session = self._sessions.get(sid)
            if session is None:
                if len(self._sessions) >= self._max_sessions:
                    oldest = min(
                        (entry for entry in self._sessions.values() if entry.calls == 0),
                        key=lambda entry: entry.last_used,
                        default=None,
                    )
                    if oldest is None:
                        return None
                    oldest.close_worker()
                    del self._sessions[oldest.session_id]
                session = self._sessions[sid] = _ReplSession(session_id=sid)
            session.calls += 1
            return session

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _exec_with_timeout(
        self,
        code: str,
        session: _ReplSession,
    ) -> tuple[str, bool]:
        try:
            if session.worker is None:
                session.worker = _ReplWorker(self._max_output)
            return session.worker.execute(code, self._timeout)
        except TimeoutError:
            session.close_worker()
            return (
                f"Execution timed out after {self._timeout} seconds. "
                "Session state was cleared.",
                False,
            )
        except (OSError, ValueError) as exc:
            session.close_worker()
            return f"REPL worker stopped: {exc}. Session state was cleared.", False


__all__ = ["ReplTool"]
