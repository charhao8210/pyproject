"""The algorithm chooser shown before Run (design approved 2026-11-11).

The user says what the program does instead of the analyzer guessing it. Each choice has slots
(the variables it draws); before Run, `slot_candidates` reads the code and lists the variables
that can fill each slot, most likely first, so the page can pre-fill them. Only declarations
and assignments are read here: nothing runs.
"""

from __future__ import annotations

import ast
import re
from typing import Any, Iterator

from .containers import assigned, container_kinds, container_windows
from .cpp_outline import cpp_outline
from .cpp_source import _node_types, _TextIndex, analyze_source, classify_type, expand_aliases, strip_code
from .linked_list import link_field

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
    "array": ("1d", "flags", "set", "2d", "rows", "text"),
    # A character map (`char a[N][M]`, `vector<string>`) before number tables (`dist`, `vis`).
    "graph": ("rows", "2d", "map"),
    "queue": ("queue", "1d"),
    "stack": ("stack", "1d"),
    "node": ("node",),
    "distance": ("1d", "2d", "map"),
    # `[False] * n` ("flags") is no queue and no distance.
    "visited": ("2d", "1d", "flags", "set", "map"),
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


def table_uses(source: str, language: str) -> dict[str, str]:
    """How the code reads each list of lists, whatever its name: "neighbours" (`for v in g[u]`, v a
    vertex), "matrix" (`adj[u][v]` decides whether v is a neighbour), or "table" (any other
    `g[r][c]`). `[[0, 1, 0], …]` alone could be a maze, an adjacency matrix or an adjacency list."""
    tree = _parsed(source) if language == "python" else cpp_outline(source)
    if tree is None:
        return {}
    uses: dict[str, str] = {}
    rank = ("matrix", "neighbours", "table")

    def note(node: ast.expr, use: str) -> None:
        name = _last_name(node)
        if name and rank.index(use) < rank.index(uses.get(name, "table")) + (name not in uses):
            uses[name] = use

    def visit(node: ast.AST, counters: frozenset[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.Lambda)):
            counters = frozenset()
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Subscript):
            note(node.value.value, "table")
        if isinstance(node, ast.For):
            called = node.iter.func.id if isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Name) else None
            row = node.iter.args[0] if called in {"enumerate", "sorted", "reversed", "list"} and node.iter.args else node.iter
            target = node.target.elts[0] if called == "enumerate" and isinstance(node.target, ast.Tuple) else node.target
            vertex = target.id if isinstance(target, ast.Name) else None
            if vertex and isinstance(row, ast.Subscript):
                if _is_vertex(vertex, node, _last_name(row.slice) if called == "enumerate" else None):
                    note(row.value, "matrix" if called == "enumerate" else "neighbours")
            elif vertex and called == "range":
                for length in ast.walk(node.iter):
                    if isinstance(length, ast.Call) and _last_name(length.func) == "len" and length.args and isinstance(length.args[0], ast.Subscript):
                        if _holds_vertex(f"{ast.unparse(length.args[0])}[{vertex}]", node):
                            note(length.args[0].value, "neighbours")
                for entry in _tested(node):
                    source_vertex = _last_name(entry.value.slice)
                    if _last_name(entry.slice) == vertex and source_vertex not in {None, *counters} and _is_vertex(vertex, node, source_vertex):
                        note(entry.value.value, "matrix")
            if called in {"range", "enumerate"} and vertex:
                counters |= {vertex}
        for child in ast.iter_child_nodes(node):
            visit(child, counters)

    visit(tree, frozenset())
    # `bfs(friends, 0)` with `def bfs(graph, start)`: one list under two names.
    for parameter, argument in _arguments(tree):
        name = _last_name(argument)
        if name and parameter in uses and rank.index(uses[parameter]) < rank.index(uses.get(name, "table")) + (name not in uses):
            uses[name] = uses[parameter]
    return uses


def _is_vertex(name: str, loop: ast.For, row: str | None) -> bool:
    """The loop treats the variable as a vertex: `vis[v]`, `dfs(v)`, `q.append(v)`, `v not in seen`.
    `dfs(r, c)` with the table's `row` before it passes a cell."""
    for node in ast.walk(loop):
        if isinstance(node, ast.Subscript) and not isinstance(node.value, ast.Subscript) and _last_name(node.slice) == name:
            return True
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") not in _NOT_A_VISIT:
            passed = [_last_name(argument) for argument in node.args]
            if name in passed and (row is None or row not in passed[: passed.index(name)]):
                return True
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)) and _last_name(node.left) == name:
            return True
    return False


def _holds_vertex(entry: str, loop: ast.For) -> bool:
    """`g[u][i]` is a vertex: `v = g[u][i]` with v used as one, `vis[g[u][i]]`, or `dfs(g[u][i])`."""
    for node in ast.walk(loop):
        if isinstance(node, ast.Assign) and ast.unparse(node.value) == entry and isinstance(node.targets[0], ast.Name):
            if _is_vertex(node.targets[0].id, loop, None):
                return True
        if isinstance(node, ast.Subscript) and ast.unparse(node.slice) == entry:
            return True
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") not in _NOT_A_VISIT and entry in map(ast.unparse, node.args):
            return True
    return False


_NOT_A_VISIT = frozenset({"print", "range", "str", "int", "float", "abs", "min", "max", "len", "chr", "ord", "printf", "to_string"})


def _tested(node: ast.AST) -> list[ast.Subscript]:
    """Every `a[b][c]` read by a condition inside the node."""
    tests = [part.test for part in ast.walk(node) if isinstance(part, (ast.If, ast.While, ast.IfExp))]
    return [
        entry for test in tests for entry in ast.walk(test)
        if isinstance(entry, ast.Subscript) and isinstance(entry.value, ast.Subscript)
    ]


def _last_name(node: ast.AST | None) -> str | None:
    """`g`, or `adj` for `self.adj`."""
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def _parsed(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _arguments(tree: ast.AST) -> list[tuple[str, ast.expr]]:
    """(parameter, value) for every call of a function the program defines, and every default."""
    parameters: dict[str, list[str]] = {}
    found: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            names = [argument.arg for argument in node.args.args]
            found += zip(reversed(names), reversed(node.args.defaults))
            parameters[node.name] = names[1:] if names[:1] == ["self"] else names
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (names := parameters.get(_last_name(node.func) or "")):
            found += zip(names, node.args)
            found += [(keyword.arg, keyword.value) for keyword in node.keywords if keyword.arg in names]
    return found


def _base(node: ast.expr) -> ast.expr:
    """`t` of `t[r][c]`."""
    while isinstance(node, ast.Subscript):
        node = node.value
    return node


def _reads_input(node: ast.AST) -> bool:
    return any(_last_name(part) in {"input", "stdin", "cin"} for part in ast.walk(node))


def _writes(node: ast.AST) -> Iterator[tuple[str | None, ast.expr | None]]:
    """(list or table, value) for `a[i] = x`, `t[r][c] += x`, `res.append(x)`, `swap(a[i], a[j])`."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            for part in target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]:
                if isinstance(part, ast.Subscript):
                    yield _last_name(_base(part)), node.value
    elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript):
        yield _last_name(_base(node.target)), None
    elif isinstance(node, ast.Call) and _last_name(node.func) in {"append", "appendleft", "insert", "extend", "push_back", "emplace_back"}:
        if isinstance(node.func, ast.Attribute) and node.args:
            yield _last_name(_base(node.func.value)), node.args[-1]
    elif isinstance(node, ast.Call) and _last_name(node.func) == "swap":
        for part in node.args:
            if isinstance(part, ast.Subscript):
                yield _last_name(_base(part)), None


def filled_in_loops(source: str, language: str) -> tuple[str, ...]:
    """The lists and tables the loops compute, the one to watch first: those made anew in every
    round (`row = []`) last, the most deeply nested first. Copying the input into a list
    (`a.append(int(input()))`, `cin >> a[i]`) computes nothing."""
    tree = _parsed(source) if language == "python" else cpp_outline(source)
    found: dict[str, tuple[bool, int]] = {}

    def visit(node: ast.AST, loops: tuple[ast.AST, ...]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.Lambda)):
            loops = ()
        elif isinstance(node, (ast.For, ast.While)):
            loops = (*loops, node)
        for name, value in _writes(node) if loops else ():
            if name and not (value is not None and _copies_input(value, loops[-1])):
                anew = any(isinstance(target, ast.Name) and target.id == name for loop in loops for target, _ in assigned(loop))
                found[name] = min(found.get(name, (True, 0)), (anew, -len(loops)))
        for child in ast.iter_child_nodes(node):
            visit(child, loops)

    if tree is not None:
        visit(tree, ())
    return tuple(sorted(found, key=found.__getitem__))


def computed_first(names: list[str], source: str, language: str) -> list[str]:
    """Array candidates with the ones the loops compute (`cnt[x] += 1`) before the input."""
    filled = filled_in_loops(source, language)
    return sorted(names, key=lambda name: filled.index(_field(name)) if _field(name) in filled else len(filled))


def _copies_input(value: ast.expr, loop: ast.For | ast.While) -> bool:
    """`int(input())`, or `l` after `l, r = map(int, input().split())` in the same loop."""
    if _reads_input(value):
        return True
    read = {part.id for target, given in assigned(loop) if _reads_input(given) for part in ast.walk(target) if isinstance(part, ast.Name)}
    # C++: `cin >> x;`
    read |= {
        part.id for line in ast.walk(loop) if isinstance(line, ast.Expr) and isinstance(line.value, ast.BinOp) and _reads_input(line)
        for part in ast.walk(line) if isinstance(part, ast.Name)
    }
    counted = {part.id for part in ast.walk(loop.target) if isinstance(part, ast.Name)} if isinstance(loop, ast.For) else set()
    if isinstance(loop, ast.For) and _reads_input(loop.iter):
        read |= counted
    called = {id(part.func) for part in ast.walk(value) if isinstance(part, ast.Call)}
    names = {part.id for part in ast.walk(value) if isinstance(part, ast.Name) and id(part) not in called}
    return bool(names & read) and names <= read | counted and not any(isinstance(part, ast.BinOp) for part in ast.walk(value))


def row_loops(source: str, language: str) -> tuple[tuple[str, str, int, int], ...]:
    """(table, row variable, first line, last line) of every `for row in m:`, `for i, row in enumerate(m):`."""
    # shortcut: Python only; GDB stops on `for (auto &row : m)` only as the loop begins.
    found = []
    for loop in ast.walk(_parsed(source) or ast.Module([], [])) if language == "python" else ():
        if isinstance(loop, ast.For):
            table, target = loop.iter, loop.target
            if isinstance(table, ast.Call) and _last_name(table.func) == "enumerate" and table.args and isinstance(target, ast.Tuple):
                table, target = table.args[0], target.elts[-1]
            if isinstance(table, ast.Name) and isinstance(target, ast.Name):
                found.append((table.id, target.id, loop.lineno, loop.end_lineno or loop.lineno))
    return tuple(found)


def quick_pattern(source: str, language: str) -> dict[str, Any] | None:
    """`return quick(small) + [p] + quick(big)`: the parts from left to right, the function, and
    the list it splits (its first parameter)."""
    # shortcut: Python only, and exactly three parts (`less + equal + more` too).
    for function in ast.walk(_parsed(source) or ast.Module([], [])) if language == "python" else ():
        if not isinstance(function, ast.FunctionDef):
            continue
        whole = next((argument.arg for argument in function.args.args if argument.arg != "self"), None)

        def sorted_part(value: ast.expr) -> str | None:
            if isinstance(value, ast.Call) and _last_name(value.func) == function.name and value.args:
                return _last_name(value.args[0])
            return None

        # `left = quick(small)` before `return left + [p] + right`
        results = {_last_name(target): part for target, value in assigned(function) if (part := sorted_part(value))}
        for node in ast.walk(function):
            added = node.value if isinstance(node, ast.Return) else None
            if not (isinstance(added, ast.BinOp) and isinstance(added.op, ast.Add) and isinstance(added.left, ast.BinOp) and isinstance(added.left.op, ast.Add)):
                continue
            low, middle, high = added.left.left, added.left.right, added.right
            if isinstance(middle, ast.List) and len(middle.elts) == 1:
                middle = middle.elts[0]
            parts = [sorted_part(low) or results.get(_last_name(low)), _last_name(middle), sorted_part(high) or results.get(_last_name(high))]
            if whole and all(parts) and len(set(parts)) == 3:
                return {"parts": parts, "function": function.name, "whole": whole}
    return None


def neighbour_cells(source: str, language: str) -> frozenset[str]:
    """Names holding a coordinate one step from another: `tx = x + dx[k]`, or `u, v = r + a, c + b`
    with `for a, b in …`. Two of them are the cell being looked at, not the one the search is on."""
    tree = _parsed(source) if language == "python" else cpp_outline(source)
    if tree is None:
        return frozenset()
    pairs = list(assigned(tree))
    steps = {target.id for target, value in pairs if isinstance(target, ast.Name) and isinstance(value, ast.Subscript)}
    for target, value in [*pairs, *((loop.target, loop.iter) for loop in ast.walk(tree) if isinstance(loop, ast.For))]:
        # `dx, dy = dirs[k]`, `for dx, dy in dirs`; an `enumerate` counts, it does not step.
        if isinstance(target, (ast.Tuple, ast.List)) and _last_name(getattr(value, "func", None)) not in {"enumerate", "map"}:
            steps |= {part.id for part in target.elts if isinstance(part, ast.Name)}
    popped = {
        part.id for target, value in pairs if isinstance(value, ast.Call) for part in ast.walk(target) if isinstance(part, ast.Name)
    }
    found = set()
    for target, value in pairs:
        if not (isinstance(target, ast.Name) and isinstance(value, ast.BinOp) and isinstance(value.op, (ast.Add, ast.Sub))):
            continue
        for start, step in ((value.left, value.right), (value.right, value.left)):
            moves = any(isinstance(part, (ast.Subscript, ast.Attribute)) or (isinstance(part, ast.Name) and part.id in steps - popped) for part in ast.walk(step))
            if moves and isinstance(start, (ast.Name, ast.Subscript, ast.Attribute)) and target.id not in {part.id for part in ast.walk(value) if isinstance(part, ast.Name)}:
                found.add(target.id)
    return frozenset(found)


def membership_names(source: str, language: str) -> frozenset[str]:
    """Names the code tests with `in` (`v not in dist`): what they hold is what was reached."""
    tree = _parsed(source) if language == "python" else None
    return frozenset(
        name for node in ast.walk(tree) if isinstance(node, ast.Compare)
        for operator, held in zip(node.ops, node.comparators) if isinstance(operator, (ast.In, ast.NotIn))
        if (name := _last_name(held))
    ) if tree else frozenset()


# `while cur:`, `while len(q) > 0:`, `while head < len(q):`: the list a search runs on.
_WHILE_LIST = re.compile(r"\bwhile\s+(?:\w+\s*<\s*)?(?:len\s*\(\s*)?([A-Za-z_]\w*)\s*\)?\s*(?::|>|!=)")


def character_maps(source: str, language: str) -> list[str]:
    """Names of the character maps (`char a[N][M]`, `vector<string>`) the code declares."""
    return [name for name, shape in _shapes(source, language)[0].items() if shape == "rows"]


def _shapes(source: str, language: str) -> tuple[dict[str, str], frozenset[str]]:
    """Name -> shape, and the names that are only a second choice (`_python_shapes`)."""
    try:
        return (_cpp_shapes(source), frozenset()) if language == "cpp" else _python_shapes(source)
    except (SyntaxError, ValueError):
        return {}, frozenset()


_COUNTER = re.compile(r"\bfor\s*\(\s*(?:[\w:<>]+\s+)?(\w+)\s*=|\bfor\s+(\w+)\s+in\s+range\(")


def slot_candidates(source: str, language: str) -> dict[str, list[str]]:
    """Slot → variable names of the code that fit it, most likely first."""
    return ranked_candidates(source, language)[0]


def ranked_candidates(source: str, language: str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """`slot_candidates` plus, per slot, the names with a real sign they fill it: used that
    way (`q.pop()`) or named for it (`vis`). Optional slots are pre-filled only from those."""
    shapes, second = _shapes(source, language)
    windows = {_field(name): window.kind for name, window in container_windows(source, language).items()}
    kinds = {**{name: kind for name, kind in windows.items() if kind == "stack"}, **container_kinds(source, language)}
    graphs = {name for name, use in table_uses(source, language).items() if use == "neighbours"}
    tested = membership_names(source, language)
    looped_on = {*_WHILE_LIST.findall(source), *(name for name, kind in windows.items() if kind == "queue")} if language == "python" else set()
    looped = [vertex for _, vertex in neighbour_loops(source)]
    # shortcut: one regex per language over the whole text, no scopes; a counter anywhere is skipped.
    counters = {name for pair in _COUNTER.findall(source) for name in pair if name}
    result = {}
    likely = {}
    for slot in SLOTS:
        fits = _FITS[slot]
        # A list used as a queue holds whatever it holds (`todo = [[0, 1]]`, cells of a maze).
        names = [name for name, shape in shapes.items() if shape in fits or kinds.get(_field(name)) == slot]
        if slot in {"queue", "stack"}:
            # `visited = [False] * 5` is a list too, but nothing waits in it.
            names = [name for name in names if _field(name) not in _PREFERRED["visited"] or kinds.get(_field(name)) == slot]
        elif slot in {"visited", "distance"}:
            names = [name for name in names if not (shapes[name] == "map" and _field(name) in graphs)]
        if slot == "current":  # a looped name indexes the graph, so it is an integer even when the declarations miss it
            names += [name for name in dict.fromkeys(looped) if name not in names]
            shapes = {**shapes, **{name: "int" for name in looped}}

        def rank(name: str, slot: str = slot, fits: tuple[str, ...] = fits) -> tuple[int, ...]:
            used_as = 0 if kinds.get(_field(name)) == slot or shapes[name] == slot or (slot == "current" and name in looped) else 1
            if slot == "current" and name in looped:
                if name in counters:
                    return (0, 1, 0)  # a candidate, after the other looped names
                return (0, -len(looped) + looped.index(name), 0)  # the looped vertex first
            preferred = _PREFERRED[slot]
            shape = fits.index(shapes[name]) if shapes[name] in fits else 0
            named = preferred.index(_field(name)) if _field(name) in preferred else len(preferred)
            # `while cur:` runs on the queue; `v not in dist` asks whether v was reached.
            sign = _field(name) not in looped_on if slot == "queue" else _field(name) not in tested if slot == "visited" else 0
            return (used_as, name in second, sign if slot == "queue" else 0, named, sign, shape)

        result[slot] = sorted(names, key=rank)
        likely[slot] = [
            name for name in result[slot]
            if (rank(name)[0] == 0 or _field(name) in _PREFERRED[slot] or (slot == "visited" and _field(name) in tested))
            and not (slot == "current" and name in counters)
        ]
    return result, likely


def _field(name: str) -> str:
    """`s.items` → `items`: a field is used and named like a variable."""
    return name.rpartition(".")[2]


def _is_own_field(target: ast.expr) -> bool:
    """`self.x`, in a method of the class that has the field."""
    return isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"


def _python_shapes(source: str) -> tuple[dict[str, str], frozenset[str]]:
    """Name -> shape, from what each name is assigned, passed, or used as. The second value holds
    the names no assignment shows as a list, and parameters that are another name of a listed one:
    they are offered after the others."""
    tree = ast.parse(source)
    node_classes = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        and any(
            _is_own_field(target) and link_field([target.attr])  # `n.next = …` in a list class makes that no node
            for statement in ast.walk(node)
            if isinstance(statement, ast.Assign)
            for target in statement.targets
        )
    }
    assignments = sorted(
        ((target.lineno, target.col_offset, target.id, value) for target, value in assigned(tree) if isinstance(target, ast.Name)),
        key=lambda item: item[:2],
    )
    # `m = []` says nothing about its entries; the first `m.append(list(input()))` does.
    appended: dict[str, ast.expr] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append" and node.args:
            appended.setdefault(_last_name(node.func.value) or "", node.args[0])
    shapes: dict[str, str] = {}
    texts: set[str] = set()  # names known to hold one string
    for _, _, name, value in assignments:
        shape = _python_shape(value, node_classes, texts)
        if isinstance(value, ast.List) and not value.elts and name in appended:
            shape = _filled_shape(appended[name], assignments, node_classes, texts)
        if shape == "text" or (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "join"):
            texts.add(name)
        if shape and name not in shapes:
            shapes[name] = shape
    # A parameter holds what its calls pass (`two_sum(list(…), 10)`, `dfs(0, set())`).
    arguments = _arguments(tree)
    second = {parameter for parameter, value in arguments if parameter not in shapes and isinstance(value, ast.Name) and value.id in shapes}
    passed: dict[str, str] = {}
    for parameter, value in [*arguments, *arguments]:  # twice: `dfs(v, seen)` passes one on
        shape = {**passed, **shapes}.get(value.id) if isinstance(value, ast.Name) else _python_shape(value, node_classes, texts)
        if shape and shape != "int":
            passed.setdefault(parameter, shape)
    for name, shape in passed.items():
        shapes.setdefault(name, shape)
    # Whatever it came from (`b = a[:]`, `g = read()`), `b[i]` or `len(b)` makes it a list.
    for name, shape in _used_shapes(tree).items():
        if name not in shapes:
            shapes[name] = shape
            second.add(name)
    # Parameters, loop variables and plain assignments: candidates for the current vertex.
    numbers = [(node.lineno, node.col_offset, node.arg) for node in ast.walk(tree) if isinstance(node, ast.arg)]
    numbers += [(node.lineno, node.col_offset, node.id) for loop in ast.walk(tree) if isinstance(loop, ast.For) for node in ast.walk(loop.target) if isinstance(node, ast.Name)]
    numbers += [
        (line, column, name) for line, column, name, value in assignments
        if _python_shape(value, node_classes) is None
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
    return shapes, frozenset(second)


def _filled_shape(entry: ast.expr, assignments: list[tuple[int, int, str, ast.expr]], node_classes: set[str], texts: set[str]) -> str:
    """The shape of a list filled by `append(entry)`: only a whole row makes it a table or a map
    (`edges.append([u, v])` and `path.append("A")` stay lists)."""
    if isinstance(entry, ast.Name):
        entry = next((value for _, _, name, value in assignments if name == entry.id), entry)
    if isinstance(entry, ast.Constant) or (isinstance(entry, ast.List) and entry.elts):
        return "1d"
    shape = _python_shape(ast.List(elts=[entry]), node_classes, texts)
    return "2d" if shape == "1d" and _python_shape(entry, node_classes, texts) == "1d" else shape or "1d"


_LIST_METHODS = frozenset({"append", "pop", "sort", "insert", "extend", "reverse"})


def _used_shapes(tree: ast.AST) -> dict[str, str]:
    """Names the code uses as a list (`nums[i]`, `len(nums)`), a list of lists, or a dict."""
    found: dict[str, str] = {}
    rank = ("2d", "map", "1d")
    classes = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    objects = {_last_name(target) for target, value in assigned(tree) if isinstance(value, ast.Call) and _last_name(value.func) in classes}
    for node in ast.walk(tree):
        held, shape = None, "1d"
        if isinstance(node, ast.Subscript):
            held = node.value
            if isinstance(held, ast.Subscript):
                held, shape = held.value, "2d"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len" and node.args:
            held = node.args[0]
        elif isinstance(node, ast.For) and isinstance(node.iter, ast.Subscript):
            held, shape = node.iter.value, "1d" if isinstance(node.iter.slice, ast.Slice) else "2d"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            held = node.func.value if node.func.attr in _LIST_METHODS | {"items", "keys", "get"} else None
            shape = "1d" if node.func.attr in _LIST_METHODS else "map"
        if isinstance(held, ast.Name) and held.id not in objects and rank.index(shape) <= rank.index(found.get(held.id, "1d")):
            found[held.id] = shape
    return found


def _python_shape(value: ast.expr, node_classes: set[str], texts: set[str] = frozenset()) -> str | None:
    def is_rows(element: ast.expr) -> bool:
        if isinstance(element, ast.IfExp):
            return is_rows(element.body) or is_rows(element.orelse)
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
        if isinstance(element, ast.IfExp):
            return is_text(element.body) or is_text(element.orelse)
        while isinstance(element, ast.Call) and isinstance(element.func, ast.Attribute) and element.func.attr in {"strip", "rstrip", "lstrip"}:
            element = element.func.value
        if isinstance(element, ast.BinOp) and isinstance(element.op, (ast.Mult, ast.Add)):  # `"." * 14`
            return is_text(element.left) or is_text(element.right)
        return (isinstance(element, ast.Constant) and isinstance(element.value, str)) or (
            isinstance(element, ast.Call) and _last_name(element.func) in {"input", "readline"}
        )

    if isinstance(value, ast.IfExp):
        return _python_shape(value.body, node_classes, texts) or _python_shape(value.orelse, node_classes, texts)
    if isinstance(value, ast.List):
        if value.elts and all(is_text(element) for element in value.elts):
            return "rows"
        return "2d" if value.elts and all(is_rows(element) for element in value.elts) else "1d"
    if isinstance(value, ast.ListComp):
        return "rows" if is_text(value.elt) else "2d" if is_rows(value.elt) else "flags" if _is_flag(value.elt) else "1d"
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mult) and isinstance(value.left, ast.List):
        if value.left.elts and all(_is_flag(element) for element in value.left.elts):
            return "flags"
        return "2d" if any(is_rows(element) for element in value.left.elts) else "1d"
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mult) and is_text(value):
        return "text"
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):  # `[0] + list(…)`
        return _python_shape(value.left, node_classes, texts) or _python_shape(value.right, node_classes, texts)
    if isinstance(value, (ast.Dict, ast.DictComp)):
        return "map"
    if isinstance(value, (ast.Set, ast.SetComp)):
        return "set"
    if isinstance(value, ast.Attribute) and link_field([value.attr]) and node_classes:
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


def _is_flag(element: ast.expr) -> bool:
    return isinstance(element, ast.Constant) and isinstance(element.value, bool)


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
    aliases = {**model.aliases, **model.macros}  # `#define ll long long` too
    shapes: dict[str, str] = {}
    for declared_line, name, type_text in entries:
        if name in shapes or any(first <= declared_line <= last for first, last in members):
            continue
        line = lines[declared_line - 1] if 0 < declared_line <= len(lines) else ""
        match = re.search(rf"(?<![\w.:>]){re.escape(name)}\s*((?:\[[^\]]*\]\s*)+)", line)
        dimensions = match.group(1).count("[") if match else 0
        base = expand_aliases(type_text, aliases).strip()
        if _STRING_ROWS.match(base) or (re.fullmatch(r"(?:std::)?string", base) and dimensions == 1):
            shapes[name] = "rows"
            continue
        if re.fullmatch(r"(?:std::)?string", base) and dimensions == 0:
            shapes[name] = "text"
            continue
        classified = classify_type(type_text, dimensions, aliases, model.node_types)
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
