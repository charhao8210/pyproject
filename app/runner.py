from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .analyzer import analyze_execution
from .tracer import DEFAULT_MAX_STEPS, MAX_RUN_STEPS
from .validator import validate_source


# Mostly spent recording steps: 5,000 of them take about 2 s, twice that on a slower computer.
DEFAULT_TIMEOUT_SECONDS = 10.0
# GDB stops at every line (10-15 ms each), so a C++ trace needs far longer than the
# program itself.
CPP_TIMEOUT_SECONDS = 30.0


class ExecutionTimeoutError(TimeoutError):
    pass


class WorkerExecutionError(RuntimeError):
    pass


def run_debugger(
    source: str,
    *,
    stdin_text: str = "",
    language: str = "python",
    timeout_seconds: float | None = None,
    max_steps: int | None = None,
    extra_views: Iterable[str] = (),
    choice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if timeout_seconds is None:
        timeout_seconds = CPP_TIMEOUT_SECONDS if language == "cpp" else DEFAULT_TIMEOUT_SECONDS
    if language == "cpp":
        from .cpp_runner import CppExecutionTimeoutError, run_cpp_debugger

        try:
            return run_cpp_debugger(
                source,
                stdin_text=stdin_text,
                timeout_seconds=timeout_seconds,
                max_steps=DEFAULT_MAX_STEPS if max_steps is None else max_steps,
                extra_views=extra_views,
                choice=choice,
            )
        except CppExecutionTimeoutError as error:
            raise ExecutionTimeoutError(str(error)) from error
    if language != "python":
        raise ValueError(f"Unsupported language: {language}")

    validate_source(source)
    if max_steps is None:
        max_steps = MAX_RUN_STEPS
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")

    project_root = Path(__file__).resolve().parent.parent
    bootstrap = (
        "import runpy,sys;"
        f"sys.path.insert(0,{str(project_root)!r});"
        "runpy.run_module('app.worker',run_name='__main__')"
    )
    command = [sys.executable, "-I", "-S", "-c", bootstrap]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    with tempfile.TemporaryDirectory(
        prefix="visual-debugger-",
        ignore_cleanup_errors=True,
    ) as workdir:
        trace_path = Path(workdir) / "trace.jsonl"
        final_stdout = None
        payload = json.dumps(
            {
                "code": source,
                "stdin": stdin_text,
                "max_steps": max_steps,
                "max_recorded": min(max_steps, DEFAULT_MAX_STEPS),
                "trace_file": trace_path.name,
            }
        )  # Plain ASCII both ways: `-I` makes the worker read and write in the system's code page.
        try:
            completed = subprocess.run(
                command,
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                cwd=workdir,
                creationflags=creation_flags,
                check=False,
            )
        except subprocess.TimeoutExpired:
            steps, status, error = _recover_timeout(
                _read_checkpoint_steps(trace_path),
                timeout_seconds,
            )
            result = {
                "source": source,
                "stdin": stdin_text,
                "steps": steps,
                "status": status,
                "error": error,
            }
        else:
            if completed.returncode != 0:
                detail = completed.stderr.strip()
                print(detail, file=sys.stderr)
                raise WorkerExecutionError(
                    f"Debugger 內部錯誤，這次沒有執行結果（{detail.rpartition(chr(10))[2] or completed.returncode}）。"
                    "完整訊息在執行伺服器的視窗裡。"
                )

            try:
                ending = json.loads(completed.stdout)
            except json.JSONDecodeError as error:
                raise WorkerExecutionError("The debugger subprocess returned invalid JSON.") from error
            final_stdout = ending.pop("stdout", None)
            result = {"source": source, "stdin": stdin_text, "steps": _read_checkpoint_steps(trace_path), **ending}

    result["language"] = "python"
    _mark_exception_origin(result["steps"])
    _mark_input_error(result["steps"], source)
    if result["status"] == "completed" and result["steps"] and result["steps"][-1]["event"] == "exception":
        # Tracing ends with the RecursionError the tracer raises, and the program caught it.
        result["steps"][-1]["exception"]["hint"] = "程式用 except 接住了這個錯誤並正常結束，之後的步驟沒有記錄；stdout 是完整的輸出。"
    result["algorithm"] = analyze_execution(
        source, result["steps"], language="python", extra_views=extra_views, choice=choice, final_stdout=final_stdout
    )
    return result


def _mark_exception_origin(steps: list[dict[str, Any]]) -> None:
    """Point the final exception step at the line that raised it.

    An uncaught Python exception unwinds frame by frame, so the trace ends on the outermost
    caller (`print(check(x))`); the first exception event of that unwinding is the `raise`.
    """
    if not steps or steps[-1].get("event") != "exception":
        return
    origin = len(steps) - 1
    while origin > 0 and steps[origin - 1].get("event") in {"exception", "return"}:
        origin -= 1
    while steps[origin].get("event") != "exception":
        origin += 1
    first, last = steps[origin], steps[-1]
    if (first.get("line"), first.get("function")) != (last.get("line"), last.get("function")):
        last["exception"] = {**last["exception"], "origin": {"line": first.get("line"), "function": first.get("function")}}


def _mark_input_error(steps: list[dict[str, Any]], source: str) -> None:
    """An EOFError, or a ValueError on a line that reads input, most likely means the test
    data does not match what the program reads (left from another program, or empty)."""
    error = steps[-1].get("exception") if steps and steps[-1].get("event") == "exception" else None
    if not error or error.get("type") not in {"EOFError", "ValueError"}:
        return
    lines = source.splitlines()
    line = (error.get("origin") or {}).get("line") or steps[-1].get("line") or 0
    text = lines[line - 1] if 0 < line <= len(lines) else ""
    if error["type"] == "EOFError" or re.search(r"\binput\s*\(|\bstdin\b", text):
        steps[-1]["exception"] = {**error, "hint": "請確認 Test data 符合程式的輸入格式。"}


def _recover_timeout(
    steps: list[dict[str, Any]],
    timeout_seconds: float,
) -> tuple[list[dict[str, Any]], str, dict[str, str]]:
    """Close a checkpointed trace with exactly one terminal `stopped` step."""
    error = {
        "type": "TimeoutError",
        "message": f"Execution exceeded the {timeout_seconds:g} second timeout.",
    }
    if steps and steps[-1].get("event") == "stopped":
        # The trace already ended at the step limit; only returning the result
        # missed the deadline, so keep that terminal step instead of adding one.
        return steps, "step_limit", steps[-1].get("exception") or error
    if len(steps) >= DEFAULT_MAX_STEPS:
        # It ran on past the recorded steps: the last of them is not where it was stopped.
        return steps, "timeout", error
    if steps:
        stopped = {key: value for key, value in steps[-1].items() if key != "return_value"}
        stopped["step"] = len(steps)
        stopped["event"] = "stopped"
        stopped["exception"] = error
        return [*steps, stopped], "timeout", error
    return (
        [
            {
                "step": 0,
                "event": "stopped",
                "filename": "<user_code>",
                "function": "<module>",
                "line": 1,
                "locals": {},
                "globals": {},
                "stack": [],
                "stdout": "",
                "exception": error,
            }
        ],
        "timeout",
        error,
    )


def _read_checkpoint_steps(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    steps: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            step = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(step, dict):
            steps.append(step)
    return steps
