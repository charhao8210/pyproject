"""Build a recursion tree (one node per function call) from a trace's call stacks."""

from __future__ import annotations

import re
from typing import Any


MAX_TREE_NODES = 400
MAX_LABEL_LENGTH = 48
# A list argument or return value shows this many entries, then `…`.
MAX_LABEL_ITEMS = 8
# `S::` of a member function's name.
_CPP_CLASS = re.compile(r"^(?:\w+(?:<[^()]*>)?::)+")
_CPP_CHAR_VALUE = re.compile(r"-?\d+ ('(?:\\.|[^'\\])*')")


def build_recursion_tree(
    steps: list[dict[str, Any]],
    language: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return the tree plus, for every step, the node that is executing and its parameter names.

    Nodes are created in call order and never removed: `start_step` is the step where the call
    begins and `end_step` the last step its frame was on the stack (None while still running).
    """
    nodes: list[dict[str, Any]] = []
    path: list[int | None] = []
    # C++: the frame last listed at each level of the stack, outermost first.
    known: list[dict[str, Any]] = []
    entry_lines: dict[str, int] = {}
    per_step: list[dict[str, Any]] = []
    truncated = False
    call_count = 0
    returned = False

    for index, step in enumerate(steps):
        frames = step.get("stack") or []
        depth = int(step.get("depth", len(frames)))
        if language == "cpp":
            # `stack` lists the outermost frame and the innermost ones, like Python's.
            hidden = max(depth - len(frames), 0)
            listed = {level + hidden if level else 0: frame for level, frame in enumerate(frames)}
            keep = _shared_depth(known, listed, depth)
            if returned:
                keep = min(keep, len(known) - 1)
            if known and len(known) == depth and _starts_new_call(known[-1], frames[-1], entry_lines):
                keep = min(keep, depth - 1)
            del known[depth:]
            known.extend({} for _ in range(depth - len(known)))
            for level, frame in listed.items():
                known[level] = frame
        else:
            # Python steps carry the full depth and a `call` event for every call, which is
            # enough even when `stack` keeps only the innermost frames of a deep recursion.
            keep = depth - 1 if step.get("event") == "call" else depth
        keep = max(0, min(keep, len(path)))

        for node_id in path[keep:]:
            if node_id is not None:
                nodes[node_id]["end_step"] = index - 1
        path = path[:keep]

        for level in range(keep, depth):
            if len(nodes) >= MAX_TREE_NODES:
                truncated = True
                path.append(None)
                continue
            frame = _frame_at(frames, depth, level)
            label, title, params = _call_label(step, frame, is_top=level == depth - 1, language=language)
            parent = path[-1] if path else None
            # Calls are numbered in the order they start; the root (main / <module>) has none.
            if parent is not None:
                call_count += 1
            nodes.append({
                "id": len(nodes),
                "order": call_count if parent is not None else None,
                "parent": parent,
                "function": frame.get("function"),
                "label": label,
                "title": title,
                "params": params,
                "start_step": index,
                "end_step": None,
                "return_value": None,
                # The exception that ended the call instead (Python).
                "exception": None,
            })
            entry_lines.setdefault(str(frame.get("function")), frame.get("line"))
            path.append(len(nodes) - 1)

        current = path[-1] if path else None
        returned = step.get("event") == "return"
        if returned and current is not None and "return_value" in step:
            nodes[current]["return_value"] = _format_value(step["return_value"], language)
        elif returned and current is not None:
            nodes[current]["exception"] = step.get("raised") or None
        per_step.append({
            "current": current,
            "uses": list(nodes[current]["params"]) if current is not None else [],
        })

    return {"nodes": nodes, "truncated": truncated}, per_step


def _frame_at(frames: list[dict[str, Any]], depth: int, level: int) -> dict[str, Any]:
    """Frame at stack `level` when `frames` holds the outermost frame plus the innermost ones."""
    if depth <= len(frames):
        return frames[level]
    inner_start = depth - (len(frames) - 1)
    if level == 0:
        return frames[0]
    if level >= inner_start:
        return frames[1 + level - inner_start]
    return {"function": "…", "line": None}


def _shared_depth(known: list[dict[str, Any]], listed: dict[int, dict[str, Any]], depth: int) -> int:
    """How many calls of the previous C++ step's stack are still running, from the outermost.

    A level the step does not list did not change: a call that begins has a stop of its own
    first, where it is the innermost.
    """
    shared = min(len(known), depth)
    for level, now in listed.items():
        if level >= shared:
            break
        before = known[level]
        if before.get("function") != now.get("function"):
            return level
        # C++ callers carry their return address (`pc`): a frame made by another call site is
        # a new call (`fib(n - 1)` returned, `fib(n - 2)` began) even if it never left its first line.
        if level + 1 < shared and before.get("pc") != now.get("pc"):
            return level + 1
    return shared


def _starts_new_call(before: dict[str, Any], now: dict[str, Any], entry_lines: dict[str, int]) -> bool:
    """Detect a call that replaces a sibling at the same depth, e.g. `f(n - 1) + f(n - 2)`."""
    # GDB traces only report lines, so a sibling call shows up as the same function at the same
    # depth jumping back to its first line with different arguments. A loop at the top of the
    # function also returns to that line, but keeps the same arguments.
    return (
        before.get("function") == now.get("function")
        and before.get("args") != now.get("args")
        and before.get("line") != now.get("line")
        and now.get("line") == entry_lines.get(str(now.get("function")))
    )


def _call_label(
    step: dict[str, Any],
    frame: dict[str, Any],
    *,
    is_top: bool,
    language: str,
) -> tuple[str, str, list[str]]:
    """Return the node label (argument values only, to keep the tree narrow), the full
    `name=value` text for the tooltip, and the parameter names."""
    function = str(frame.get("function") or "?")
    if function == "<module>":
        return function, function, []
    if language == "cpp":
        function = _CPP_CLASS.sub("", function)
        arguments = _CPP_CHAR_VALUE.sub(r"\1", str(frame.get("args") or ""))
        # GDB writes a container argument as `...` or `std::vector of length 3`; the step has read it.
        # A `char` is written out there, so any text read is a `string`.
        read = {name: {**value, "c_type": "string"} for name, value in (step.get("locals") or {}).items() if is_top and value.get("type") in {"list", "tuple", "set", "str"}}
        pairs = [
            (name, _format_value(read[name], language) if name in read and value[:1] not in "\"'" else value)
            for name, value in re.findall(r"([A-Za-z_]\w*)=((?:'(?:\\.|[^'\\])*'|[^,])*)", arguments)
            if name != "this"
        ]
    elif is_top and step.get("event") == "call":
        # At a Python call event the frame's locals are exactly its parameters, in order.
        pairs = [(name, _format_value(value)) for name, value in (step.get("locals") or {}).items()]
    else:
        return f"{function}(…)", f"{function}(…)", []
    values = ",".join(value.strip() for _, value in pairs)
    full = ", ".join(f"{name}={value.strip()}" for name, value in pairs)
    return _clip(f"{function}({values})"), f"{function}({full})", [name for name, _ in pairs]


def _format_value(value: Any, language: str = "python") -> str:
    if not isinstance(value, dict):
        return "?"
    kind = value.get("type")
    if kind == "str":
        text = str(value.get("value", ""))
        single = len(text) == 1 and "string" not in str(value.get("c_type"))
        return repr(text) if language == "python" or single else f'"{text}"'
    if kind == "bool":
        text = "True" if value.get("value") else "False"
        return text.lower() if language == "cpp" else text
    if kind == "none":
        return "None"
    if kind in {"int", "float"}:
        return str(value.get("value"))
    if kind in {"list", "tuple", "set", "frozenset"}:
        # The values themselves (user's choice 2026-11-23: `merge_sort([5,2,4])`, not `list[3]`).
        items = value.get("items") or []
        texts = [_format_value(item, language) for item in items[:MAX_LABEL_ITEMS]]
        if len(items) > MAX_LABEL_ITEMS or value.get("truncated"):
            texts.append("…")
        opening, closing = {"list": "[]", "tuple": "()"}.get(kind, "{}")
        return f"{opening}{','.join(texts)}{closing}"
    if kind == "dict":
        return f"dict[{len(value.get('entries') or [])}]"
    if kind == "reference":
        return "…"
    return str(value.get("value", kind))


def _clip(text: str) -> str:
    return text if len(text) <= MAX_LABEL_LENGTH else f"{text[: MAX_LABEL_LENGTH - 1]}…"
