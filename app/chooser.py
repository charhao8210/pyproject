"""The algorithm chooser shown before Run (design approved 2026-11-11).

The user says what the program does instead of the analyzer guessing it. Each choice has slots
(the variables it draws); before Run, `slot_candidates` reads the code and lists the variables
that can fill each slot, most likely first, so the page can pre-fill them. Only declarations
and assignments are read here: nothing runs.
"""

from __future__ import annotations

import ast
import re

from .containers import container_kinds
from .cpp_source import _node_types, _TextIndex, analyze_source, classify_type, expand_aliases, strip_code

# Choice id → (label, slots in order). "other" keeps the analyzer's own guess.
CHOICES: dict[str, tuple[str, tuple[str, ...]]] = {
    "array": ("Array simulation", ("array",)),
    "sorting": ("Sorting", ("array",)),
    "stack": ("Stack", ("stack",)),
    "queue": ("Queue", ("queue",)),
    "linked_list": ("Linked List", ("node",)),
    "bfs": ("BFS", ("graph", "current", "queue", "visited", "distance")),
    "dfs": ("DFS", ("graph", "current", "stack", "visited")),
    "recursion": ("Recursion", ()),
    "other": ("Other", ()),
}
SLOTS = ("array", "graph", "queue", "stack", "node", "distance", "visited", "current")
# Slots the user may leave empty (「不用」): nothing is drawn for them then. They are pre-filled
# only from a `likely` candidate, so a wrong guess does not tick cells (2026-11-17 design).
OPTIONAL_SLOTS = {
    ("bfs", "visited"), ("bfs", "distance"),
    ("dfs", "stack"), ("dfs", "visited"),
    ("bfs", "current"), ("dfs", "current"),
}

# Which shapes of variable fit each slot, and the names put first.
_FITS = {
    # A set is drawn as bars of its sorted values, a list of lists as one cell per row, and
    # characters (a map's rows, one string) one cell per character, after the numbers.
    "array": ("1d", "set", "2d", "rows", "text"),
    # A character map (`char a[N][M]`, `vector<string>`) before number tables (`dist`, `vis`).
    "graph": ("rows", "2d", "map"),
    "queue": ("queue", "1d"),
    "stack": ("stack", "1d"),
    "node": ("node",),
    "distance": ("1d", "2d"),
    "visited": ("2d", "1d", "set"),
    "current": ("int",),
}
_PREFERRED = {
    "array": ("arr", "a", "nums", "values", "data"),
    "graph": ("graph", "g", "adj", "adjacency", "edges", "tree", "grid", "maze", "board", "mp", "map"),
    "queue": ("q", "queue", "que", "frontier", "dq"),
    "stack": ("st", "stack", "stk", "s"),
    "node": ("head", "root", "first"),
    "distance": ("dist", "dis", "distance", "d", "dp", "depth", "level", "step", "steps", "cost", "time"),
    "visited": ("vis", "visited", "seen", "used", "done", "mark", "marked", "went", "vst", "book", "inq"),
    "current": ("u", "node", "current", "vertex", "now", "cur"),
}


_NEIGHBOUR_LOOPS = (
    re.compile(r"\bfor\s*\([^;:)]*:\s*([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*\)"),
    re.compile(r"\bfor\s+[^:\n]*?\bin\s+([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*:"),
    re.compile(r"\b([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*\.\s*size\s*\(\s*\)"),
    re.compile(r"\blen\s*\(\s*([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*\)"),
)


def neighbour_loops(source: str) -> tuple[tuple[str, str], ...]:
    """`(g, x)` for each loop over `g[x]`'s neighbours in the source, first seen first."""
    found = sorted((match.start(), match.groups()) for pattern in _NEIGHBOUR_LOOPS for match in pattern.finditer(source))
    return tuple(dict.fromkeys(groups for _, groups in found))


def character_maps(source: str, language: str) -> list[str]:
    """Names of the character maps (`char a[N][M]`, `vector<string>`) the code declares."""
    try:
        shapes = _cpp_shapes(source) if language == "cpp" else _python_shapes(source)
    except (SyntaxError, ValueError):
        return []
    return [name for name, shape in shapes.items() if shape == "rows"]


_COUNTER = re.compile(r"\bfor\s*\(\s*(?:[\w:<>]+\s+)?(\w+)\s*=|\bfor\s+(\w+)\s+in\s+range\(")


def slot_candidates(source: str, language: str) -> dict[str, list[str]]:
    """Slot → variable names of the code that fit it, most likely first."""
    return ranked_candidates(source, language)[0]


def ranked_candidates(source: str, language: str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """`slot_candidates` plus, per slot, the names with a real sign they fill it: used that
    way (`q.pop()`) or named for it (`vis`). Optional slots are pre-filled only from those."""
    try:
        shapes = _cpp_shapes(source) if language == "cpp" else _python_shapes(source)
    except (SyntaxError, ValueError):
        shapes = {}
    kinds = container_kinds(source, language)
    looped = [vertex for _, vertex in neighbour_loops(source)]
    # shortcut: one regex per language over the whole text, no scopes; a counter anywhere is skipped.
    counters = {name for pair in _COUNTER.findall(source) for name in pair if name}
    result = {}
    likely = {}
    for slot in SLOTS:
        fits = _FITS[slot]
        # A list used as a queue holds whatever it holds (`todo = [[0, 1]]`, cells of a maze).
        names = [name for name, shape in shapes.items() if shape in fits or kinds.get(_field(name)) == slot]
        if slot == "current":  # a looped name indexes the graph, so it is an integer even when the declarations miss it
            names += [name for name in dict.fromkeys(looped) if name not in names]
            shapes = {**shapes, **{name: "int" for name in looped}}

        def rank(name: str, slot: str = slot, fits: tuple[str, ...] = fits) -> tuple[int, int, int]:
            used_as = 0 if kinds.get(_field(name)) == slot or shapes[name] == slot or (slot == "current" and name in looped) else 1
            if slot == "current" and name in looped:
                if name in counters:
                    return (0, 1, 0)  # a candidate, after the other looped names
                return (0, -len(looped) + looped.index(name), 0)  # the looped vertex first
            preferred = _PREFERRED[slot]
            shape = fits.index(shapes[name]) if shapes[name] in fits else 0
            return (used_as, preferred.index(_field(name)) if _field(name) in preferred else len(preferred), shape)

        result[slot] = sorted(names, key=rank)
        likely[slot] = [
            name for name in result[slot] if (rank(name)[0] == 0 or _field(name) in _PREFERRED[slot]) and not (slot == "current" and name in counters)
        ]
    return result, likely


def _field(name: str) -> str:
    """`s.items` → `items`: a field is used and named like a variable."""
    return name.rpartition(".")[2]


def _is_own_field(target: ast.expr) -> bool:
    """`self.x`, in a method of the class that has the field."""
    return isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"


def _python_shapes(source: str) -> dict[str, str]:
    tree = ast.parse(source)
    node_classes = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        and any(
            _is_own_field(target) and target.attr == "next"  # `n.next = …` in a list class makes that no node
            for statement in ast.walk(node)
            if isinstance(statement, ast.Assign)
            for target in statement.targets
        )
    }
    assignments = sorted(
        (
            (node.lineno, node.col_offset, target.id, node.value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            if isinstance(target, ast.Name)
        ),
        key=lambda item: item[:2],
    )
    shapes: dict[str, str] = {}
    texts: set[str] = set()  # names known to hold one string
    for _, _, name, value in assignments:
        shape = _python_shape(value, node_classes, texts)
        if shape == "text" or (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "join"):
            texts.add(name)
        if shape and name not in shapes:
            shapes[name] = shape
    # Parameters, loop variables and plain assignments: candidates for the current vertex.
    numbers = [(node.lineno, node.col_offset, node.arg) for node in ast.walk(tree) if isinstance(node, ast.arg)]
    numbers += [(node.lineno, node.col_offset, node.id) for loop in ast.walk(tree) if isinstance(loop, ast.For) for node in ast.walk(loop.target) if isinstance(node, ast.Name)]
    numbers += [
        (line, column, name) for line, column, name, value in assignments
        if _python_shape(value, node_classes) is None and not (isinstance(value, ast.Constant) and isinstance(value.value, str))
    ]
    for _, _, name in sorted(numbers):
        shapes.setdefault(name, "int")
    # A container or a node kept in an object: `self.items = []` and `s = Stack()` → `s.items`.
    fields: dict[str, dict[str, str]] = {}
    for owner in ast.walk(tree):
        if not isinstance(owner, ast.ClassDef) or owner.name in node_classes:
            continue
        for node in ast.walk(owner):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                continue
            shape = _python_shape(node.value, node_classes, texts)
            if isinstance(node.value, ast.Name):
                shape = shapes.get(node.value.id)  # `self.head = n`
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if _is_own_field(target) and shape not in (None, "int"):
                    fields.setdefault(owner.name, {}).setdefault(target.attr, shape)
    # shortcut: only an object a variable is given directly; `a = [Stack()]` or an object inside
    # another one is not offered, until a program needs it.
    for _, _, name, value in assignments:
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            for field, shape in fields.get(value.func.id, {}).items():
                shapes.setdefault(f"{name}.{field}", shape)
    return shapes


def _python_shape(value: ast.expr, node_classes: set[str], texts: set[str] = frozenset()) -> str | None:
    def is_rows(element: ast.expr) -> bool:
        return isinstance(element, (ast.List, ast.ListComp)) or (
            isinstance(element, ast.BinOp) and isinstance(element.left, ast.List)
        ) or (isinstance(element, ast.Call) and isinstance(element.func, ast.Name) and element.func.id == "list")

    def is_text(element: ast.expr) -> bool:
        if isinstance(element, ast.Call) and isinstance(element.func, ast.Name) and element.func.id == "list" and element.args:
            element = element.args[0]  # `list(input())`: a row of characters
        if isinstance(element, ast.Subscript) and isinstance(element.slice, ast.Slice):
            # `chars[i * m:(i + 1) * m]` is a map's row; `s[i:i + 2]` is only a substring.
            start = element.slice.lower
            return (
                isinstance(element.value, ast.Name) and element.value.id in texts
                and start is not None and any(isinstance(node, ast.Mult) for node in ast.walk(start))
            )
        return (isinstance(element, ast.Constant) and isinstance(element.value, str)) or (
            isinstance(element, ast.Call) and isinstance(element.func, ast.Name) and element.func.id == "input"
        )

    if isinstance(value, ast.List):
        if value.elts and all(is_text(element) for element in value.elts):
            return "rows"
        return "2d" if value.elts and all(is_rows(element) for element in value.elts) else "1d"
    if isinstance(value, ast.ListComp):
        return "rows" if is_text(value.elt) else "2d" if is_rows(value.elt) else "1d"
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mult) and isinstance(value.left, ast.List):
        return "2d" if any(is_rows(element) for element in value.left.elts) else "1d"
    if isinstance(value, (ast.Dict, ast.DictComp)):
        return "map"
    if isinstance(value, (ast.Set, ast.SetComp)):
        return "set"
    if isinstance(value, ast.Attribute) and value.attr == "next" and node_classes:
        return "node"
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return "text"
    if isinstance(value, ast.Call):
        function = value.func
        called = function.id if isinstance(function, ast.Name) else function.attr if isinstance(function, ast.Attribute) else ""
        if called in node_classes:
            return "node"
        if called in {"input", "strip", "rstrip", "lstrip", "upper", "lower"}:
            return "text"
        if called == "deque":
            return "queue"
        if called in {"dict", "defaultdict"}:
            return "map"
        if called in {"set", "frozenset"}:
            return "set"
        if called in {"list", "sorted", "split"}:
            return "1d"
    return None


_STRING_ROWS = re.compile(r"^(?:std::)?vector\s*<\s*(?:std::)?string\s*>$")


def _cpp_shapes(source: str) -> dict[str, str]:
    model = analyze_source(source)
    text = strip_code(source)
    lines = text.split("\n")
    index = _TextIndex(text)
    # Struct members (`Node *next`) are fields, not variables.
    members = [(index.line_of(start), index.line_of(end)) for start, end in _node_types(text, index)[1]]
    entries = sorted(
        (declared_line, name, type_text)
        for (_, name), declarations in model.declared_types.items()
        for declared_line, type_text in declarations
    )
    shapes: dict[str, str] = {}
    for declared_line, name, type_text in entries:
        if name in shapes or any(first <= declared_line <= last for first, last in members):
            continue
        line = lines[declared_line - 1] if 0 < declared_line <= len(lines) else ""
        match = re.search(rf"(?<![\w.:>]){re.escape(name)}\s*((?:\[[^\]]*\]\s*)+)", line)
        dimensions = match.group(1).count("[") if match else 0
        base = expand_aliases(type_text, model.aliases).strip()
        if _STRING_ROWS.match(base) or (re.fullmatch(r"(?:std::)?string", base) and dimensions == 1):
            shapes[name] = "rows"
            continue
        if re.fullmatch(r"(?:std::)?string", base) and dimensions == 0:
            shapes[name] = "text"
            continue
        classified = classify_type(type_text, dimensions, model.aliases, model.node_types)
        kind = classified[0] if classified else None
        if kind == "array" and classified[1] == "text":
            shapes[name] = "text"  # a C string
            continue
        if kind == "matrix" and classified[1] == "text":
            shapes[name] = "rows"  # `char a[N][M]`: a character map
            continue
        if (
            kind == "plain" and dimensions == 0 and classified[1] == ""
            and not re.search(r"\b(?:char|bool|float|double)\b|pair\s*<", base)
            and not re.search(rf"(?<![\w.:>]){re.escape(name)}\s*\(", line)
        ):
            shapes[name] = "int"
            continue
        shape = {
            "array": "1d", "vector": "1d", "bits": "1d",
            "matrix": "2d", "nested": "2d", "vector_array": "2d",
            "queue": "queue", "deque": "queue", "stack": "stack", "list": "node",
            "set": "set", "multiset": "set",
        }.get(kind or "")
        if shape:
            shapes[name] = shape
    return shapes
