"""Stack and queue views: which containers a program uses as a stack or a queue, and their models.

Approved layout (2026-11-11): a stack stands upright with its top first and shows only the
10 entries nearest the top; a queue lies front-left to back-right and a long one shows its
first 6 and last 2 entries. Pushed entries are `added` (blue), entries the line reads are
`reading` (dashed yellow), popped ones simply disappear.
"""

from __future__ import annotations

import ast
import re
from typing import Any, Iterator, NamedTuple

from .cpp_outline import cpp_outline

MAX_STACK_SHOWN = 10
# An entry with at most this many values (`(row, column, distance)`) is written out.
MAX_TUPLE_SHOWN = 5
QUEUE_HEAD = 6
QUEUE_TAIL = 2

# `queue<pair<int, int>> q`, `std::stack<int> st`, `deque<int> dq`; priority_queue is a heap
# and is not drawn (the user's choice), and `vector<queue<int>>` is not one queue.
_CPP_DECLARATION = re.compile(
    r"(?<![\w:])(?:std::)?(queue|stack|deque)\s*<(?:[^<>;]|<(?:[^<>;]|<[^<>;]*>)*>)*>\s*([A-Za-z_]\w*)"
)
_PY_LIST_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*(?:append|pop|popleft|insert|appendleft)\s*\(")


def container_kinds(source: str, language: str) -> dict[str, str]:
    """Name → "stack" or "queue" for every container the code uses as one, in source order.

    C++ goes by the declared type (a deque is drawn as a queue). A Python list is a queue when
    the code takes from its front (`pop(0)`, `popleft()`), a stack when it pushes with
    `append` and takes with a bare `pop()`; one filled only from its front is the other way
    round (`_from_front`). Any other list stays an array.
    """
    kinds: dict[str, str] = {}
    if language == "cpp":
        # shortcut: only the first name of a declaration (`queue<int> a, b;` finds `a`); extend
        # if students declare several queues on one line.
        for match in _CPP_DECLARATION.finditer(source):
            kinds.setdefault(match.group(2), "stack" if match.group(1) == "stack" else "queue")
        return kinds
    for name in dict.fromkeys(_PY_LIST_CALL.findall(source)):
        ends = _ends_used(source, name)
        if _from_front(ends):
            kinds[name] = "stack" if "front pop" in ends else "queue"
        elif "front pop" in ends:
            kinds[name] = "queue"
        elif {"back pop", "back push"} <= ends:
            kinds[name] = "stack"
    return kinds


_END_CALLS = {
    "front pop": r"(?:popleft\s*\(\s*\)|pop\s*\(\s*0\s*\))",
    "back pop": r"pop\s*\(\s*\)",
    "front push": r"(?:appendleft\s*\(|insert\s*\(\s*0\s*,)",
    "back push": r"append\s*\(",
}


def _ends_used(source: str, name: str) -> set[str]:
    """Which ends of a Python list the code pushes to and pops from."""
    return {end for end, call in _END_CALLS.items() if re.search(rf"\b{re.escape(name)}\s*\.\s*{call}", source)}


def _from_front(ends: set[str]) -> bool:
    """Filled only at its front and taken from one end: `insert(0, x)` with `pop()` is a queue
    whose front is the last entry, with `pop(0)` a stack whose top is the first one."""
    return "front push" in ends and "back push" not in ends and len(ends & {"front pop", "back pop"}) == 1


class Window(NamedTuple):
    """The part of a list its index variables say is in use: from `start` (or `base`) up to `end`
    (or the list's own end); each shift is 1 where the variable names the last entry handled."""

    kind: str
    base: int
    start: str | None
    start_shift: int
    end: str | None
    end_shift: int


class Entries(list):
    """A container's entries in use, in the order the views draw them. `offset`: the index of the
    first one in the program's list, None when the list is held the other way round."""

    offset: int | None = None
    total: int | None = None


def assigned(tree: ast.AST) -> Iterator[tuple[ast.expr, ast.expr]]:
    """(target, value) of every assignment; `a, b = [], 0` gives two."""

    def pairs(target: ast.expr, value: ast.expr) -> Iterator[tuple[ast.expr, ast.expr]]:
        sides = (target, value)
        if (
            all(isinstance(side, (ast.Tuple, ast.List)) for side in sides)
            and len(target.elts) == len(value.elts)
            and not any(isinstance(item, ast.Starred) for side in sides for item in side.elts)
        ):
            for part in zip(target.elts, value.elts):
                yield from pairs(*part)
        else:
            yield target, value

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                yield from pairs(target, node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            yield node.target, node.value


def _reference(node: ast.AST) -> str | None:
    """`top` or `self.top`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
        return f"self.{node.attr}"
    return None


def _step_of(statement: ast.stmt) -> tuple[str | None, int]:
    """The variable a statement moves by one, and which way (`top += 1`, `top = top - 1`)."""
    if isinstance(statement, ast.AugAssign):
        target, operator, amount = statement.target, statement.op, statement.value
    elif (
        isinstance(statement, ast.Assign) and isinstance(statement.value, ast.BinOp)
        and _reference(statement.targets[0]) == _reference(statement.value.left)
    ):
        target, operator, amount = statement.targets[0], statement.value.op, statement.value.right
    else:
        return None, 0
    if not (isinstance(amount, ast.Constant) and amount.value == 1 and isinstance(operator, (ast.Add, ast.Sub))):
        return None, 0
    return _reference(target), 1 if isinstance(operator, ast.Add) else -1


def container_windows(source: str, language: str) -> dict[str, Window]:
    """Lists used as a stack or queue through index variables instead of `pop`: `st[top] = x`
    with a `top` that moves both ways, `q[head]` with a `head` that only moves on."""
    # shortcut: not a circular queue (`(rear + 1) % size`), which keeps drawing the whole list.
    # Extend when testers ask for it.
    try:
        tree = ast.parse(source) if language == "python" else cpp_outline(source)
    except (SyntaxError, ValueError):
        return {}
    first: dict[str, int] = {}
    for target, value in assigned(tree):
        name = _reference(target)
        try:
            number = ast.literal_eval(value)
        except (ValueError, TypeError, SyntaxError):
            continue
        if name and type(number) is int:
            first.setdefault(name, number)
    moves: dict[str, set[int]] = {}
    popped, grown = set(), set()
    # (list, index variable, written?) -> whether the variable moves on before that access.
    accesses: dict[tuple[str, str, bool], bool] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"pop", "popleft", "insert", "appendleft", "remove"}:
                popped.add(_reference(node.func.value))
            elif node.func.attr in {"append", "push_back"}:
                grown.add(_reference(node.func.value))
        for body in (getattr(node, "body", None), getattr(node, "orelse", None)):
            if not isinstance(body, list):
                continue
            forward: dict[str, int] = {}
            for position, statement in enumerate(body):
                name, direction = _step_of(statement)
                if name:
                    moves.setdefault(name, set()).add(direction)
                    if direction > 0:
                        forward.setdefault(name, position)
            for position, statement in enumerate(body):
                for part in ast.walk(statement):
                    if not isinstance(part, ast.Subscript):
                        continue
                    held, index = _reference(part.value), _reference(part.slice)
                    if held and index in forward:
                        accesses.setdefault((held, index, isinstance(part.ctx, ast.Store)), forward[index] < position)
    windows: dict[str, Window] = {}
    for (held, index, written), moved_before in accesses.items():
        if held in popped:
            continue
        shift = int(moved_before)
        base = first.get(index, -shift) + shift
        known = windows.get(held)
        if written and -1 in moves[index]:
            windows[held] = Window("stack", base, None, 0, index, shift)
        elif -1 not in moves[index] and (known is None or known.kind == "queue"):
            known = known or Window("queue", 0, None, 0, None, 0)
            if not written:
                windows[held] = known._replace(start=index, start_shift=shift)
            elif held not in grown:
                windows[held] = known._replace(base=base, end=index, end_shift=shift)
    return windows


def arranged(source: str, language: str, roles: dict[str, str], windows: dict[str, Window]) -> dict[str, Window | None]:
    """The containers of `roles` (name -> "stack" / "queue") whose entries are not simply the list
    from first to last: the window in use, or None for one held the other way round."""
    found: dict[str, Window | None] = {}
    for name, kind in roles.items():
        owner, dot, field = name.rpartition(".")
        window = windows.get(f"self.{field}" if dot else name)
        if window is not None and window.kind == kind:
            # `s.items`, picked before Run, is `self.items` in the methods that move `self.top`.
            local = {key: f"{owner}.{value[5:]}" if dot and value and value.startswith("self.") else value for key, value in (("start", window.start), ("end", window.end))}
            found[name] = window._replace(**local)
        elif language == "python":
            ends = _ends_used(source, field)
            if _from_front(ends) and ("front pop" in ends) == (kind == "stack"):
                found[name] = None
    return found


def entries_in_use(value: Any, window: Window | None, indexes: dict[str, Any]) -> Any:
    """What the container holds now. Before `top` exists nothing has been pushed; `value` itself
    when an index variable holds no number."""
    if not isinstance(value, list):
        return value
    if window is None:
        entries = Entries(reversed(value))
        entries.total = getattr(value, "total", None)
        return entries
    bounds = []
    for name, shift, default in ((window.start, window.start_shift, 0 if window.end is None else window.base), (window.end, window.end_shift, window.base if window.end else len(value))):
        at = indexes.get(name, default - shift) if name else default - shift
        if not isinstance(at, int) or isinstance(at, bool):
            return value
        bounds.append(max(at + shift, 0))
    start, end = bounds[0], max(bounds)
    entries = Entries(value[start:end])
    entries.offset = start
    if window.end and end - start > len(entries) or getattr(value, "total", None):
        entries.total = (end if window.end else value.total) - start
    return entries


def entry_text(item: Any, language: str) -> str:
    """One entry as the views print it; a pair reads `(1, 2)` like the graph and grid queues."""
    if isinstance(item, list) and 0 < len(item) <= MAX_TUPLE_SHOWN:
        return f"({', '.join(entry_text(part, language) for part in item)})"
    if isinstance(item, bool):
        return ("True" if item else "False") if language == "python" else ("true" if item else "false")
    if item is None:
        return "None" if language == "python" else "?"
    if isinstance(item, float):
        return f"{item:g}"
    if isinstance(item, str):
        return repr(item) if language == "python" else f"'{item}'" if len(item) == 1 else f'"{item}"'
    if isinstance(item, list):
        # A counts table per entry (`frames` of 36 element counts) reads only by its nonzero cells.
        if not item:
            return "[]"
        cells = [f"[{index}]: {entry_text(part, language)}" for index, part in enumerate(item)
                 if not (isinstance(part, (int, float)) and not isinstance(part, bool) and part == 0)]
        return "  ".join(cells) if cells else "全 0"
    if isinstance(item, dict):
        # Its first few plain fields: `{name: 'A', t: 3}`; what they hold in turn is left out.
        plain = [(key, part) for key, part in item.items() if not isinstance(part, (dict, list))][:MAX_TUPLE_SHOWN]
        shown = [f"{key}: {entry_text(part, language)}" for key, part in plain]
        return f"{{{', '.join([*shown, *(['…'] if len(shown) < len(item) else [])])}}}"
    return str(item)


def shown_indexes(kind: str, count: int) -> list[int]:
    """Which entries are drawn, in drawing order: a stack top first, a queue front first."""
    if kind == "stack":
        return list(range(count - 1, max(count - 1 - MAX_STACK_SHOWN, -1), -1))
    if count > QUEUE_HEAD + QUEUE_TAIL + 1:
        return [*range(QUEUE_HEAD), *range(count - QUEUE_TAIL, count)]
    return list(range(count))


def reading_indexes(name: str, line_text: str, count: int) -> list[int]:
    """Entries the line reads: `q.front()` / `q[0]` the front, `st.top()` / `back()` / `st[-1]`
    the last. A line that also pops is left unmarked: the drawn state is after the pop."""
    if not count:
        return []
    quoted = re.escape(name)
    if re.search(rf"\b{quoted}\s*\.\s*pop", line_text):
        return []
    found = set()
    if re.search(rf"\b{quoted}\s*(?:\.\s*front\s*\(|\[\s*0\s*\])", line_text):
        found.add(0)
    if re.search(rf"\b{quoted}\s*(?:\.\s*(?:top|back)\s*\(|\[\s*-\s*1\s*\])", line_text):
        found.add(count - 1)
    return sorted(found)


def _drawn_reading(value: Any, reading: list[int]) -> list[int]:
    """`reading` counts from the program's ends. In a list held the other way round `q[-1]` is the
    front; in a window the index variable says which entry it is (`analyzer._mark_line_reads`)."""
    if not isinstance(value, Entries):
        return reading
    return sorted(len(value) - 1 - index for index in reading) if value.offset is None else []


def container_model(kind: str, name: str, value: Any, line_text: str, language: str) -> dict[str, Any]:
    if isinstance(value, str):
        value = list(value)  # `vector<char>` is read as one string
    if not isinstance(value, list):
        return {"renderer": kind, "ready": False}
    values = [entry_text(item, language) for item in value]
    total = getattr(value, "total", None)
    model: dict[str, Any] = {
        "renderer": kind,
        "ready": True,
        "name": name,
        "size": total if isinstance(total, int) else len(values),
        # Every entry read, for `_mark_writes`; `entries` are the ones drawn.
        "values": values,
        "entries": [{"index": index, "text": values[index]} for index in shown_indexes(kind, len(values))],
        "reading": _drawn_reading(value, reading_indexes(name, line_text, len(values))),
        "uses": [name],
    }
    if isinstance(total, int) and total > len(values):
        # shortcut: only the first 50 entries of a long C++ stack/queue are read, so a stack
        # over 50 shows its bottom part; read the tail in cpp_runner if that matters.
        model["truncated"] = True
    return model


def queue_companion(model: dict[str, Any], scope: dict[str, Any], kinds: dict[str, str], line_text: str, language: str) -> dict[str, Any] | None:
    """The queue drawn above Auto's graph or grid (the user's layout for BFS): the one that view
    already names as its frontier, else the first queue in scope."""
    named = (model.get("frontier") or {}).get("name") if model.get("renderer") == "graph" else (model.get("queue") or {}).get("name")
    candidates = [named] if named and kinds.get(named) == "queue" else []
    candidates += [name for name, kind in kinds.items() if kind == "queue"]
    for name in candidates:
        if isinstance(scope.get(name), list):
            return container_model("queue", name, scope[name], line_text, language)
    return None
