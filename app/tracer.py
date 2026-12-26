from __future__ import annotations

import builtins
import dis
import importlib
import io
import sys
import traceback
from types import FrameType, SimpleNamespace
from typing import Any, Callable

from .serializer import SerializationContext, serialize_locals, serialize_value
from .validator import MODULE_MEMBERS, SAFE_BUILTIN_NAMES, is_special


USER_FILENAME = "<user_code>"
# Steps recorded and shown. Past them a Python program runs on with its steps counted, and past
# MAX_RUN_STEPS uncounted, at full speed until it ends or the time limit does (the user's choice).
DEFAULT_MAX_STEPS = 5_000
MAX_RUN_STEPS = 50_000
MAX_STDOUT_LENGTH = 100_000
# Nested user calls allowed before the trace reports RecursionError, matching Python's default.
MAX_RECURSION_DEPTH = 1_000
RECURSION_MESSAGE = f"maximum recursion depth exceeded ({MAX_RECURSION_DEPTH} nested calls)"
# Frames kept in each step's `stack`: the outermost one plus the innermost rest.
MAX_RECORDED_FRAMES = 40


class StepLimitExceeded(BaseException):
    pass


class CappedOutput(io.TextIOBase):
    def __init__(self, limit: int = MAX_STDOUT_LENGTH) -> None:
        self.limit = limit
        self._parts: list[str] = []
        self._length = 0
        self.truncated = False

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError("write() argument must be str")
        remaining = self.limit - self._length
        if remaining > 0:
            chunk = text[:remaining]
            self._parts.append(chunk)
            self._length += len(chunk)
        if len(text) > remaining:
            self.truncated = True
        return len(text)

    def flush(self) -> None:
        return None

    def getvalue(self) -> str:
        suffix = "\n… stdout truncated …" if self.truncated else ""
        return "".join(self._parts) + suffix


def _safe_builtins(
    input_stream: io.TextIOBase,
    output: CappedOutput,
    safe_sys: SimpleNamespace,
) -> dict[str, Any]:
    allowed = {name: getattr(builtins, name) for name in SAFE_BUILTIN_NAMES}

    def safe_input(prompt: object = "") -> str:
        if prompt:
            output.write(str(prompt))
        line = input_stream.readline()
        if line == "":
            raise EOFError("EOF when reading a line")
        return line.rstrip("\r\n")

    def safe_getattr(value: object, name: str, *default: object) -> Any:
        if is_special(name):
            raise AttributeError(f"網站不支援用 getattr 讀 {name}")
        return getattr(value, name, *default)

    def safe_hasattr(value: object, name: str) -> bool:
        return not is_special(name) and hasattr(value, name)

    # Only the listed members, so `from math import sys`-style reach into a module's own
    # imports is impossible (the validator checks the same list).
    modules = {
        name: SimpleNamespace(**{member: getattr(module, member) for member in members if hasattr(module, member)})
        for name, members in MODULE_MEMBERS.items() if name != "sys" for module in [importlib.import_module(name)]
    }
    modules["sys"] = safe_sys

    def safe_import(
        name: str,
        globals: dict[str, Any] | None = None,
        locals: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> SimpleNamespace:
        del globals, locals
        if level != 0 or name not in modules or any(member not in {*MODULE_MEMBERS[name], "*"} for member in fromlist or ()):
            raise ImportError(f"網站不支援 import {name}")
        return modules[name]

    allowed["input"] = safe_input
    allowed["getattr"], allowed["hasattr"] = safe_getattr, safe_hasattr
    allowed["__import__"] = safe_import
    allowed["exit"] = allowed["quit"] = _exit
    return allowed


def _exit(code: object = None) -> None:
    """`exit()` / `sys.exit()`: the program ends normally (tracing stops there)."""
    raise SystemExit(code)


class ExecutionTracer:
    def __init__(
        self,
        output: CappedOutput,
        max_steps: int,
        on_step: Callable[[dict[str, Any]], bool | None] | None = None,
        max_recorded: int | None = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        self.output = output
        self.max_steps = max_steps
        self.max_recorded = max_steps if max_recorded is None else max_recorded
        # Steps the program ran past `max_recorded`: counted, never snapshotted.
        self.skipped = 0
        self.uncounted = False
        self.steps: list[dict[str, Any]] = []
        self.stopped = False
        self.on_step = on_step
        # The type of the last exception raised, for the calls it goes on to end.
        self.raised = ""
        # The previous step's lists, for one being sorted now (`SerializationContext.before`).
        self.lists: dict[int, dict[str, Any]] = {}

    def trace(self, frame: FrameType, event: str, arg: Any) -> Callable[..., Any] | None:
        if frame.f_code.co_filename != USER_FILENAME:
            return self.trace
        if event not in {"call", "line", "return", "exception"}:
            return self.trace

        if event == "call" and frame.f_code.co_name == "<module>":
            return self.trace
        if event == "exception":
            self.raised = "" if issubclass(arg[0], SystemExit) else arg[0].__name__
            if not self.raised:
                return self.trace

        if len(self.steps) + self.skipped >= self.max_steps - 1:
            if len(self.steps) >= self.max_recorded:
                self.uncounted = True
                sys.settrace(None)
                return None
            self._append_stopped_step(frame)
            self.stopped = True
            raise StepLimitExceeded

        if event == "call" and self._call_depth(frame) > MAX_RECURSION_DEPTH:
            # Raising from the trace function stops tracing, so the error unwinds the stack
            # without recording another step per frame. The step is shown at the caller's line,
            # which is the recursive call that went too deep.
            caller = frame.f_back if frame.f_back and frame.f_back.f_code.co_filename == USER_FILENAME else frame
            error = RecursionError(RECURSION_MESSAGE)
            if len(self.steps) < self.max_recorded:
                self._record(self._snapshot(caller, "exception", (RecursionError, error, None)))
            raise error

        if len(self.steps) < self.max_recorded:
            self._record(self._snapshot(frame, event, arg))
        else:
            self.skipped += 1
        return self.trace

    def _record(self, snapshot: dict[str, Any]) -> None:
        self.steps.append(snapshot)
        if self.on_step is not None and self.on_step(snapshot):
            self.max_recorded = len(self.steps)  # large enough: the program runs on unrecorded

    @staticmethod
    def _call_depth(frame: FrameType) -> int:
        """Count nested user function calls, not counting the module frame."""
        depth = 0
        current: FrameType | None = frame
        while current is not None:
            if current.f_code.co_filename == USER_FILENAME and current.f_code.co_name != "<module>":
                depth += 1
            current = current.f_back
        return depth

    def _snapshot(self, frame: FrameType, event: str, arg: Any) -> dict[str, Any]:
        context = SerializationContext(before=self.lists)
        self.lists = context.lists
        snapshot: dict[str, Any] = {
            "step": len(self.steps),
            "event": event,
            "filename": USER_FILENAME,
            "function": frame.f_code.co_name,
            "line": frame.f_lineno,
            "locals": serialize_locals(frame.f_locals, context=context),
            "globals": (
                {}
                if frame.f_code.co_name == "<module>"
                else serialize_locals(frame.f_globals, context=context)
            ),
            **self._stack(frame),
            "stdout": self.output.getvalue(),
        }
        if event == "return" and _ended_by_exception(frame, arg):
            snapshot["raised"] = self.raised
        elif event == "return":
            snapshot["return_value"] = serialize_value(
                arg, context=SerializationContext()
            )
        elif event == "exception":
            exception_type, exception_value, _ = arg
            snapshot["exception"] = _exception_info(exception_type, exception_value)
        return snapshot

    def _stack(self, frame: FrameType) -> dict[str, Any]:
        """Return `stack` (outermost frame plus the innermost ones) and the full `depth`.

        Deep recursion would otherwise copy every frame into every step, which makes the trace
        quadratic in size: 1,000 nested calls meant about a million frame records.
        """
        frames: list[dict[str, str | int]] = []
        current: FrameType | None = frame
        while current is not None:
            if current.f_code.co_filename == USER_FILENAME:
                frames.append(
                    {
                        "function": current.f_code.co_name,
                        "line": current.f_lineno,
                    }
                )
            current = current.f_back
        frames.reverse()
        depth = len(frames)
        if depth > MAX_RECORDED_FRAMES:
            frames = [frames[0], *frames[-(MAX_RECORDED_FRAMES - 1):]]
        return {"stack": frames, "depth": depth}

    def _append_stopped_step(self, frame: FrameType) -> None:
        context = SerializationContext()
        snapshot = {
                "step": len(self.steps),
                "event": "stopped",
                "filename": USER_FILENAME,
                "function": frame.f_code.co_name,
                "line": frame.f_lineno,
                "locals": serialize_locals(frame.f_locals, context=context),
                "globals": (
                    {}
                    if frame.f_code.co_name == "<module>"
                    else serialize_locals(frame.f_globals, context=context)
                ),
                **self._stack(frame),
                "stdout": self.output.getvalue(),
                "exception": {
                    "type": "StepLimitExceeded",
                    "message": "Execution stopped: step limit exceeded",
                },
            }
        self.steps.append(snapshot)
        if self.on_step is not None:
            self.on_step(snapshot)


def _ended_by_exception(frame: FrameType, returned: Any) -> bool:
    """Python reports a frame an exception ends as returning None too; only a frame that really
    returns (or yields: 3.13 stops at the RESUME after it) stopped on such an instruction."""
    if returned is not None:
        return False
    return not dis.opname[frame.f_code.co_code[frame.f_lasti]].startswith(("RETURN", "YIELD", "RESUME"))


def _exception_info(exception_type: type[BaseException], value: BaseException) -> dict[str, str]:
    try:
        message = str(value)
    except BaseException:
        message = "The exception message could not be rendered."
    return {"type": exception_type.__name__, "message": message}


def trace_code(
    source: str,
    stdin_text: str = "",
    max_steps: int = DEFAULT_MAX_STEPS,
    on_step: Callable[[dict[str, Any]], bool | None] | None = None,
    max_recorded: int | None = None,
) -> dict[str, Any]:
    output = CappedOutput()
    input_buffer = io.BytesIO(stdin_text.encode("utf-8"))
    input_stream = io.TextIOWrapper(input_buffer, encoding="utf-8", newline=None)
    # The tracer keeps its own recursion limit (MAX_RECURSION_DEPTH), so setrecursionlimit does nothing.
    # What a program writes to stderr is not part of its output, as on an online judge.
    safe_sys = SimpleNamespace(
        stdin=input_stream, stdout=output, stderr=CappedOutput(), exit=_exit, maxsize=sys.maxsize,
        setrecursionlimit=lambda limit: None,
    )
    tracer = ExecutionTracer(output, max_steps, on_step=on_step, max_recorded=max_recorded)
    namespace: dict[str, Any] = {
        "__name__": "__main__",
        "__builtins__": _safe_builtins(input_stream, output, safe_sys),
    }
    compiled = compile(source, USER_FILENAME, "exec")
    old_stdout = sys.stdout
    old_trace = sys.gettrace()
    status = "completed"
    error: dict[str, str] | None = None

    try:
        sys.stdout = output
        sys.settrace(tracer.trace)
        exec(compiled, namespace, namespace)
    except StepLimitExceeded:
        status = "step_limit"
        error = {
            "type": "StepLimitExceeded",
            "message": "Execution stopped: step limit exceeded",
        }
    except SystemExit:
        pass
    except BaseException as exception:
        status = "exception"
        error = _exception_info(type(exception), exception)
        if tracer.skipped:
            # No recorded step shows where it happened.
            lines = [line for frame, line in traceback.walk_tb(exception.__traceback__) if frame.f_code.co_filename == USER_FILENAME]
            error.update({"line": str(lines[-1])} if lines else {})
        else:
            _ensure_unhandled_exception_is_last(tracer.steps, error, output.getvalue())
    finally:
        sys.settrace(old_trace)
        sys.stdout = old_stdout

    result = {
        "source": source,
        "stdin": stdin_text,
        "steps": tracer.steps,
        "status": status,
        "error": error,
        # All of it, also what was printed after the last recorded step.
        "stdout": output.getvalue(),
    }
    if tracer.skipped:
        result["total_steps"] = len(tracer.steps) + tracer.skipped
        result["more_steps"] = tracer.uncounted
    return result


def _ensure_unhandled_exception_is_last(
    steps: list[dict[str, Any]],
    error: dict[str, str],
    stdout: str,
) -> None:
    matching_step = next(
        (
            step
            for step in reversed(steps)
            if step.get("event") == "exception"
            and step.get("exception", {}).get("type") == error["type"]
            and step.get("exception", {}).get("message") == error["message"]
        ),
        None,
    )
    if matching_step is None:
        # The error was raised where no exception event was recorded (for example inside a
        # builtin), so mark the last executed line as the place it failed.
        if steps:
            final_step = {key: value for key, value in steps[-1].items() if key != "return_value"}
            final_step["step"] = len(steps)
            final_step["event"] = "exception"
            final_step["exception"] = error
            final_step["stdout"] = stdout
            steps.append(final_step)
        return
    if steps and steps[-1] is matching_step:
        return
    final_step = dict(matching_step)
    final_step["step"] = len(steps)
    final_step["stdout"] = stdout
    steps.append(final_step)
