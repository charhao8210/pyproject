from __future__ import annotations

import json
import sys
from pathlib import Path

from .tracer import DEFAULT_MAX_STEPS, MAX_RECURSION_DEPTH, trace_code
from .validator import SourceValidationError, validate_source

# A trace this large stops recording and the program runs on (as past `max_recorded` steps):
# reading, analysing and sending more would take far longer than running it.
MAX_TRACE_BYTES = 60_000_000


def main() -> None:
    # The tracer reports RecursionError itself at MAX_RECURSION_DEPTH user calls; Python's own
    # limit must sit above that plus the frames of the worker and tracer.
    sys.setrecursionlimit(MAX_RECURSION_DEPTH + 400)
    payload = json.load(sys.stdin)
    source = payload.get("code", "")
    stdin_text = payload.get("stdin", "")
    max_steps = int(payload.get("max_steps", DEFAULT_MAX_STEPS))
    max_recorded = int(payload.get("max_recorded", max_steps))
    # Every step goes to this file as it happens, so a timeout keeps the steps before it.
    checkpoint = Path(payload["trace_file"]).open("w", encoding="utf-8", buffering=1)
    written = size = 0

    def write_checkpoint(step: dict) -> bool:
        nonlocal written, size
        written += 1
        size += checkpoint.write(json.dumps(step, allow_nan=False) + "\n")
        return size > MAX_TRACE_BYTES

    try:
        validate_source(source)
        result = trace_code(
            source,
            stdin_text=stdin_text,
            max_steps=max_steps,
            max_recorded=max_recorded,
            on_step=write_checkpoint,
        )
    except SourceValidationError as error:
        result = {
            "steps": [],
            "status": "validation_error",
            "error": {
                "type": "SourceValidationError",
                "message": str(error),
            },
        }

    # Only how the run ended is sent back: writing the steps a second time took longer than
    # tracing them, and made programs that had already printed their answer time out.
    for step in result["steps"][written:]:
        write_checkpoint(step)
    checkpoint.close()
    print(json.dumps({key: result[key] for key in ("status", "error", "total_steps", "more_steps", "stdout") if key in result}, allow_nan=False))


if __name__ == "__main__":
    main()
