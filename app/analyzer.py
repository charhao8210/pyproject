from __future__ import annotations

import ast
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any, Callable, Iterable

from .cpp_outline import cpp_outline
from .chooser import CHOICES, filled_in_loops, membership_names, neighbour_cells, neighbour_loops as _neighbour_loops, quick_pattern, row_loops, table_uses
from .containers import (
    Entries, arranged, container_kinds, container_model, container_windows, entries_in_use, queue_companion,
)
from .linked_list import link_field, linked_list_model, pointer_targets
from .loops import loop_jumps, loop_ranges
from .recursion import build_recursion_tree
from .serializer import MAX_ITEMS
from .inputs import input_values
from .usage import front_removed, variable_usage


MAX_VISUAL_ROWS = 30
MAX_VISUAL_COLUMNS = 40
MAX_VISUAL_ITEMS = 60


@dataclass(frozen=True)
class AlgorithmProfile:
    kind: str
    name: str
    renderer: str
    confidence: float
    evidence: tuple[str, ...]
    # Arrays the loops write, most deeply nested first: what an array view should draw.
    focus: tuple[str, ...] = ()
    # (container, index variable) for every `a[i]` in the source: an index marker is drawn
    # only on a container that variable indexes (`l[i]` does not put `i` on `v`).
    subscripts: frozenset[tuple[str, str]] = frozenset()
    # (grid, row variable, column variable) for every `a[rr][cc]` in the source, in order: the
    # cell a grid view marks as current, whatever the names (user's choice 2026-11-18).
    cell_subscripts: tuple[tuple[str, str, str], ...] = ()
    # How each distance table marks "not reached", decided from the whole trace (`_reached_rules`).
    reached_rules: tuple[tuple[str, str], ...] = ()
    # Names that point at a list node somewhere in the trace (`linked_list_model` draws them null).
    list_pointers: tuple[str, ...] = ()
    # (graph, vertex variable) for every loop over a vertex's neighbours (`for (int i : v[x])`,
    # `for y in g[x]`, `j < g[x].size()`): that variable is the vertex being visited.
    neighbour_loops: tuple[tuple[str, str], ...] = ()
    # Wall characters a visited table marks somewhere in the trace: land, not walls (`_land_characters`).
    land: frozenset[str] = frozenset()
    # (list of lists, "neighbours" / "matrix" / "table"): how the code reads it (`chooser.table_uses`).
    table_uses: tuple[tuple[str, str], ...] = ()
    # (grid, value) for the numbers a number maze blocks the search with (`_number_walls`).
    number_walls: tuple[tuple[str, int], ...] = ()
    # Names tested with `in`: a dict's keys are then what was reached (`dist = {0: 0}`).
    membership: frozenset[str] = frozenset()
    # (queue, row variable, column variable) for every `r, c = q.popleft()` (`_popped_cells`).
    popped_cells: tuple[tuple[str, str, str], ...] = ()
    # Names one step from another coordinate (`tx = x + dx[k]`): two of them are a neighbour cell.
    neighbour_cells: frozenset[str] = frozenset()
    # (table, row variable, first line, last line) of every `for row in m` (`chooser.row_loops`).
    row_loops: tuple[tuple[str, str, int, int], ...] = ()
    # How many vertices a list graph has: None goes by the `n` in scope (C++, whose arrays have a
    # fixed size), 0 means every row of a Python list, else the one value `n` has in the trace.
    vertex_count: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "renderer": self.renderer,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "method": "AST and runtime-state heuristics",
        }


class _FeatureVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.names: set[str] = set()
        self.method_calls: set[str] = set()
        self.direct_calls: set[str] = set()
        self.recursive_functions: set[str] = set()
        self.max_loop_depth = 0
        self.while_count = 0
        self.max_subscript_depth = 0
        self.subscript_writes = 0
        self._loop_depth = 0
        self._function_stack: list[str] = []

    def visit_Name(self, node: ast.Name) -> None:
        self.names.add(node.id.lower())

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._function_stack.append(node.name)
        self.generic_visit(node)
        self._function_stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute):
            self.method_calls.add(node.func.attr.lower())
        elif isinstance(node.func, ast.Name):
            name = node.func.id
            self.direct_calls.add(name.lower())
            if self._function_stack and name == self._function_stack[-1]:
                self.recursive_functions.add(name)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self._visit_loop(node)

    def visit_While(self, node: ast.While) -> None:
        self.while_count += 1
        self._visit_loop(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        depth = 1
        value = node.value
        while isinstance(value, ast.Subscript):
            depth += 1
            value = value.value
        self.max_subscript_depth = max(self.max_subscript_depth, depth)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.subscript_writes += sum(
            isinstance(target, (ast.Subscript, ast.Tuple))
            for target in node.targets
        )
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if isinstance(node.target, ast.Subscript):
            self.subscript_writes += 1
        self.generic_visit(node)

    def _visit_loop(self, node: ast.For | ast.While) -> None:
        self._loop_depth += 1
        self.max_loop_depth = max(self.max_loop_depth, self._loop_depth)
        self.generic_visit(node)
        self._loop_depth -= 1


def analyze_execution(
    source: str,
    steps: list[dict[str, Any]],
    *,
    language: str = "python",
    extra_views: Iterable[str] = (),
    choice: dict[str, Any] | None = None,
    final_stdout: str | None = None,
) -> dict[str, Any]:
    """`choice` is what the user picked before Run (`chooser.CHOICES`): its views are drawn as
    picked instead of guessed, and a picked variable without data says so (`missing`).
    `final_stdout` is the whole output, for the last step: it stops before its line runs (C++), and
    a long Python program goes on after it."""
    decoded: dict[int, Any] = {}
    homes = [step.pop("homes", {}) for step in steps]
    scopes = [_decode_scope(step, decoded) for step in steps]
    cell_subscripts = _cell_subscripts(source)
    _mark_words(scopes, {grid for grid, _, _ in cell_subscripts})
    edge_ids = _edge_id_lists(source)
    uses = {name: use for name, use in table_uses(source, language).items() if name not in edge_ids}
    shapes = _runtime_shapes(scopes, edge_ids, uses, {grid for grid, _, _ in cell_subscripts})
    recursive = False
    if language == "cpp":
        profile = _classify_cpp(source, shapes)
    else:
        tree = ast.parse(source, filename="<user_code>", mode="exec")
        features = _FeatureVisitor()
        features.visit(tree)
        profile = _classify(features, shapes)
        recursive = bool(features.recursive_functions)
    profile = _with_focus(profile, source, language)
    if not recursive:
        profile = _with_table(profile, source, language, scopes, uses)
    profile = replace(
        profile,
        subscripts=_subscripts(source),
        cell_subscripts=cell_subscripts,
        neighbour_loops=_neighbour_loops(source),
        table_uses=tuple(uses.items()),
        membership=membership_names(source, language),
        popped_cells=_popped_cells(source) if language == "python" else _cpp_popped_cells(source),
        neighbour_cells=neighbour_cells(source, language),
        row_loops=row_loops(source, language),
        vertex_count=_vertex_count(scopes) if language == "python" else None,
    )
    kinds = container_kinds(source, language)
    if kinds and profile.renderer in {"array", "execution"}:
        # A program built around a stack or queue draws it, not its arrays.
        name, kind = next(iter(kinds.items()))
        profile = replace(profile, kind=kind, name=kind.capitalize(), renderer=kind, confidence=0.9, evidence=(f"push/pop on {name}",), focus=(name,))

    # Every view the user can pick is computed up front, so switching views needs no re-run.
    catalog = _view_catalog(scopes, steps, set(extra_views), kinds, uses)
    linked = next((view["variable"] for view in catalog if view["renderer"] == "linked_list"), None)
    if linked and profile.renderer in {"array", "execution"}:
        profile = replace(profile, kind="linked_list", name="Linked list", renderer="linked_list", confidence=0.9, evidence=(f"nodes linked by next from {linked}",), focus=(linked,))
    chosen = choice if choice and choice.get("algorithm") in CHOICES and choice["algorithm"] != "other" else None
    usage = variable_usage(source, language, steps, scopes)
    # A linked list reads its pointers, `l.head` included, from the serialized step itself.
    fields = [name for name in (chosen or {}).get("variables", {}).values() if "." in name and chosen["algorithm"] != "linked_list"]
    windows = container_windows(source, language)
    # The `top` that says how much of `s.items` is in use is a field of `s` too.
    fields += [
        f"{name.rpartition('.')[0]}.{index[5:]}" for name in fields if (window := windows.get(f"self.{name.rpartition('.')[2]}"))
        for index in (window.start, window.end) if index and index.startswith("self.")
    ]
    renamed = _add_fields(fields, steps, scopes)
    plan = _choice_plan(chosen, scopes, catalog, uses) if chosen else None
    if plan and chosen["algorithm"] == "sorting" and (plan["renderer"] != "grid" or _holds_words(scopes, plan["name"])):
        # Merge sort that returns new lists: the picked array never changes, the merge happens
        # in `result` (user's choice 2026-11-23, mockup merge-mock.png option A).
        plan["merge"] = _merge_pattern(source)
        # Quicksort that joins new lists: `small + [p] + big` as one row (user's choice 2026-12-26).
        plan["quick"] = None if plan["merge"] else quick_pattern(source, language)
        if plan["merge"] or plan["quick"]:
            # Numbers are bars, words cells; words of one length would otherwise be a grid.
            plan["row_renderer"] = "array" if plan["renderer"] == "array" else "cells"
            plan["renderer"] = "merge"
    if plan:
        profile = replace(profile, kind=chosen["algorithm"], name=plan["label"], renderer=plan["renderer"], confidence=1.0, evidence=())
    if profile.renderer == "linked_list" or any(view["renderer"] == "linked_list" for view in catalog):
        # Names that hold a node somewhere in the trace, and the picked one: null, they are `head → ∅`.
        pointers = {name for step in steps for name in pointer_targets(step)}
        if plan and plan["renderer"] == "linked_list" and plan["name"]:
            pointers.add(plan["name"])
        profile = replace(profile, list_pointers=tuple(sorted(pointers)))
    # Once an algorithm is picked, the View picker's grids and graphs mark only picked variables too.
    view_picks = {key: plan.get(key, "") for key in ("visited", "distance", "frontier", "current")} if plan else None
    if profile.kind in {"bfs", "dfs", "grid_traversal"}:
        profile = replace(profile, number_walls=_number_walls(source, language, scopes))
    # Stacks and queues whose entries in use are not the whole list from first to last.
    roles = {**{name: window.kind for name, window in windows.items() if name.lower() in FRONTIER_NAMES}, **kinds}
    if plan and plan["renderer"] in {"stack", "queue"}:
        roles[plan["name"]] = plan["renderer"]
    elif plan and plan["companion"]:
        roles[plan["companion"][1]] = plan["companion"][0]
    in_use = arranged(source, language, roles, windows)
    held_scopes = []
    indexes: dict[str, Any] = {}  # each `top` / `head` as last seen, for a call that cannot see it
    for scope in scopes:
        indexes.update({name: scope[name] for window in in_use.values() if window for name in (window.start, window.end) if name in scope})
        entries = {name: entries_in_use(scope[name], window, indexes) for name, window in in_use.items() if name in scope}
        held_scopes.append({**scope, **entries} if entries else scope)
    drawn_names = _names_in_scope(plan["name"], homes, scopes) if plan else []
    source_lines = source.split("\n")
    recursion_tree, recursion_steps = (
        build_recursion_tree(steps, language)
        if any(view["renderer"] == "recursion_tree" for view in catalog)
        else (None, [])
    )
    if plan and plan["renderer"] == "merge" and recursion_tree:
        plan["call_labels"] = {node["id"]: node["label"] for node in recursion_tree["nodes"] if node["parent"] is not None}

    ranges = loop_ranges(source, language)
    loops = loop_jumps(steps, ranges)
    inputs = input_values(source, language, steps)
    extents = _grid_extents(scopes)
    for name, length in _shown_lengths(steps, scopes, source_lines, language, ranges).items():
        height, width = extents.get(name, (0, 0))
        extents[name] = (max(height, length), width)
    picked_tables = tuple(name for name in ((plan or {}).get("visited"), (plan or {}).get("distance")) if name)
    profile = replace(profile, reached_rules=_reached_rules(scopes, picked_tables))
    visited_names = ("vis", "visited", "seen", (plan or {}).get("visited") or "")
    profile = replace(profile, land=_land_characters(scopes, visited_names, dict(profile.reached_rules)))
    last_ready: dict[str, dict[str, Any]] = {}
    previous: dict[str, dict[str, Any]] = {}
    # The "infinity" placeholder values seen in each array so far (`_mark_infinite`).
    sentinels: dict[str, set[Any]] = {}
    spells_infinity = bool(_INFINITY_SPELLINGS.search(source))
    frames = _frame_keys(steps, recursion_steps)
    for index, (step, scope) in enumerate(zip(steps, scopes)):
        # The array views show the whole list (`scope`), every other view what its container holds.
        held = held_scopes[index]
        # A function's local seen in another call (merge sort's `a` after a return) is another object.
        other_frame = index > 0 and frames[index] != frames[index - 1]
        step["usage"] = usage[index]
        step["loop"] = loops[index]
        step["inputs"] = inputs[index]
        line_text = _line_text(step, source_lines, language)
        for inside, name in renamed[index].items():
            line_text = line_text.replace(inside, name)
        if plan:
            recursion_state = recursion_steps[index] if recursion_steps else None
            # The merge view keeps its last merge in `plan`, so only another name gets a copy.
            drawn = plan if drawn_names[index] == plan["name"] else {**plan, "name": drawn_names[index]}
            automatic = _chosen_model(drawn, profile, _shown_scope(plan["renderer"], scope, held), step, recursion_state, language, extents, line_text)
        else:
            automatic = _visualization_for(profile, _shown_scope(profile.renderer, scope, held), step, extents, line_text, language)
        if not plan and profile.renderer == "call_tree" and recursion_steps and recursion_tree and recursion_tree["nodes"]:
            # A function calling itself reads best as its recursion tree: every call with its
            # arguments (`fib(4)`, `fib(3)`) and returned value, not a chain of bare `fib()`.
            automatic = {"renderer": "recursion_tree", "ready": True, **recursion_steps[index]}
        # At a C++ function's return its own containers are already destroyed: not out of scope.
        ending = step.get("event") == "return" and not other_frame
        visualization = _carry(AUTO_VIEW, automatic, last_ready, step, ending and previous.get(AUTO_VIEW))
        previous_scope = scopes[index - 1] if index else None
        previous_held = held_scopes[index - 1] if index else None
        _mark_writes(visualization, previous.get(AUTO_VIEW), held, previous_held, _moved_local(visualization, step, steps[index - 1], other_frame))
        _mark_line_reads(visualization, step, held, source_lines, language)
        _mark_infinite(visualization, sentinels, spells_infinity)
        _mark_sorting(visualization, step)
        if visualization.get("renderer") in {"graph", "grid"} and visualization.get("ready") and not visualization.get("carried"):
            # BFS: Auto draws the queue above the graph or grid (the user's layout).
            companion = (
                _chosen_companion(plan, held, line_text, language)
                if plan
                else queue_companion(visualization, held, kinds, line_text, language)
            )
            if companion is not None:
                _mark_writes(companion, (previous.get(AUTO_VIEW) or {}).get("container"), held, previous_held, _moved_local(companion, step, steps[index - 1], other_frame))
                _mark_line_reads(companion, step, held, source_lines, language)
                visualization = {**visualization, "container": companion, "uses": _unique_names([*visualization.get("uses", []), companion["name"]])}
        previous[AUTO_VIEW] = visualization
        step["visualization"] = visualization

        views: dict[str, dict[str, Any]] = {}
        for view in catalog:
            if view.get("pending"):
                continue
            recursion_state = recursion_steps[index] if recursion_steps else None
            shown = _shown_scope(view["renderer"], scope, held)
            model = _view_model(view, profile, shown, step, recursion_state, language, extents, line_text, view_picks)
            model = _carry(view["id"], model, last_ready, step, ending and previous.get(view["id"]))
            _mark_writes(model, previous.get(view["id"]), shown, previous_scope if shown is scope else previous_held, _moved_local(model, step, steps[index - 1], other_frame))
            _mark_line_reads(model, step, shown, source_lines, language)
            _mark_infinite(model, sentinels, spells_infinity)
            _mark_sorting(model, step)
            previous[view["id"]] = model
            views[view["id"]] = model
        step["views"] = views

    _orient_graphs(steps)
    _show_line_effects(steps, final_stdout, source_lines, language)

    if plan and not _choice_drawn(plan, steps):
        for step in steps:
            step["visualization"] = {"renderer": plan["renderer"], "ready": False, "missing": plan["name"], "uses": []}
    elif plan:
        # Before the picked variable has data (`g` filled from input), say from which step it
        # is drawn instead of an empty view that looks like a failure.
        first = next((step["step"] for step in steps if step["visualization"].get("ready")), None)
        for step in steps:
            if step["step"] == first:
                break
            step["visualization"] = {**step["visualization"], "waiting": plan["name"], "first_step": first}
    # The profile can name a renderer whose data never shows up (a 1D `dp` for a
    # "DP table"); Auto then falls back to the first view that draws something.
    if not plan and not any(step["visualization"].get("ready") for step in steps):
        fallback = next(
            (
                view["id"]
                for view in catalog
                if view["renderer"] != "execution"
                and not view.get("pending")
                and any(step["views"][view["id"]].get("ready") for step in steps)
            ),
            None,
        )
        if fallback is None and any(view["renderer"] == "execution" for view in catalog):
            fallback = "execution"
        if fallback is not None:
            for step in steps:
                step["visualization"] = step["views"][fallback]

    result = profile.as_dict()
    result["views"] = catalog
    # What Auto actually draws (after any fallback), for the view picker's label.
    drawn = [step["visualization"].get("renderer") for step in steps if step["visualization"].get("ready")]
    result["auto_renderer"] = (
        max(set(drawn), key=drawn.count) if drawn else "execution"
    )
    if recursion_tree is not None:
        result["recursion_tree"] = recursion_tree
    if plan:
        result["choice"] = {"algorithm": chosen["algorithm"], "label": plan["label"], "variables": plan["variables"]}
    if language == "cpp":
        result["method"] = "C++ source and runtime-state heuristics"
    return result


def _mark_words(scopes: list[dict[str, Any]], tables: set[str]) -> None:
    """Turn every list of strings that ends up with rows of different lengths into `_Words`, from
    its first step on: `["pear", "", ""]` alone looks like a map being read. `tables`: names read
    cell by cell (`cin >> a[i][j]`), whose last row can still be short when the trace ends."""
    last = {
        name: value for scope in scopes for name, value in scope.items()
        if type(value) is list and value and isinstance(value[0], str) and any(value) and all(isinstance(row, str) for row in value)
    }
    words = {
        name for name, value in last.items()
        if len({len(row) for row in _used_rows(value) if row}) > 1 and not (name in tables and _being_read(value))
    }
    for scope in scopes:
        for name in words & scope.keys():
            if type(scope[name]) is list:
                scope[name] = _Words(scope[name])


def _names_in_scope(name: str, homes: list[dict[str, str]], scopes: list[dict[str, Any]]) -> list[str]:
    """The name of a picked C++ array at every step: `nums` of `main` is `arr` inside
    `bubble(int arr[], int n)`, and a picked `arr` is outside the array it last stood for (before
    the first call, the one it always stands for)."""
    owners = {home for links in homes for home, parameter in links.items() if parameter == name}
    owner = owners.pop() if len(owners) == 1 else None
    names = []
    for links, scope in zip(homes, scopes):
        owner = next((home for home, parameter in links.items() if parameter == name), owner)
        names.append(name if name in scope else next((known for known in (links.get(name), owner) if known in scope), name))
    return names


def _shown_scope(renderer: str, scope: dict[str, Any], held: dict[str, Any]) -> dict[str, Any]:
    return scope if renderer in {"array", "cells", "merge"} else held


def _vertex_count(scopes: list[dict[str, Any]]) -> int:
    """The `n` of a Python program, 0 without one: `for n in g[u]` makes it a vertex, no count."""
    counts = {scope["n"] for scope in scopes if _is_index(scope.get("n"))}
    return counts.pop() if len(counts) == 1 else 0


def _number_walls(source: str, language: str, scopes: list[dict[str, Any]]) -> tuple[tuple[str, int], ...]:
    """The number a search does not walk on, per number maze, from the condition that lets it move:
    `g[nx][ny] == 0 and …` (then the other number is the wall) or `if g[nx][ny] == 1: continue`.

    A maze the search writes to (sinking islands) has none, and neither has one with several
    numbers left over: which of them block is not known.
    """
    tree = ast.parse(source) if language == "python" else cpp_outline(source)
    open_values: dict[str, set[int]] = {}
    walls: dict[str, set[int]] = {}
    changed: set[str] = set()

    def cell_of(node: ast.expr) -> str | None:
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Subscript) and isinstance(node.value.value, ast.Name):
            return node.value.value.id
        return None

    def visit(node: ast.AST, counters: frozenset[str]) -> None:
        def scanned(cell: ast.Subscript) -> bool:
            """`g[i][j]` with both indexes counting: the maze is being read or searched for a start."""
            return all(isinstance(index, ast.Name) and index.id in counters for index in (cell.slice, cell.value.slice))

        if isinstance(node, ast.FunctionDef):
            counters = frozenset()
        if isinstance(node, ast.For) and isinstance(node.iter, ast.Call) and getattr(node.iter.func, "id", "") in {"range", "enumerate"}:
            target = node.target.elts[0] if isinstance(node.target, ast.Tuple) else node.target
            counters |= {getattr(target, "id", "")}
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and cell_of(node) and not scanned(node):
            changed.add(cell_of(node))
        if isinstance(node, ast.If):
            leaves = len(node.body) == 1 and (
                isinstance(node.body[0], ast.Continue)
                or isinstance(node.body[0], ast.Return) and getattr(node.body[0].value, "value", node.body[0].value) in (None, False, 0)
            )
            joined = isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or if leaves else ast.And)
            for test in node.test.values if joined else [node.test]:
                equal, cell, number = True, test, None
                if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.NotEq)):
                    equal, cell, number = isinstance(test.ops[0], ast.Eq), test.left, getattr(test.comparators[0], "value", None)
                elif isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
                    cell, number = test.operand, 0
                elif cell_of(test):
                    equal, number = False, 0
                if cell_of(cell) and type(number) is int and not scanned(cell):
                    (open_values if equal != leaves else walls).setdefault(cell_of(cell), set()).add(number)
        for child in ast.iter_child_nodes(node):
            visit(child, counters)

    visit(tree, frozenset())
    found = []
    for name in (open_values.keys() | walls.keys()) - changed:
        grids = {id(scope[name]): scope[name] for scope in scopes if _is_grid(scope.get(name))}
        numbers = {cell for grid in grids.values() for row in grid for cell in row if _is_index(cell)}
        left = numbers - open_values.get(name, set())
        blocked = walls.get(name) or (left if len(left) == 1 else set())
        found += [(name, number) for number in sorted(blocked)]
    return tuple(found)


def _add_fields(names: list[str], steps: list[dict[str, Any]], scopes: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Put `s.items` (a field picked before Run) in every scope that can see the object `s` holds,
    whatever it is called there: in its own methods it is `self`. Returns, per step, what the
    code calls the field there (`self.items`) → its picked name."""
    renamed: list[dict[str, str]] = [{} for _ in steps]
    for name in names:
        owner, _, field = name.partition(".")
        held = None  # the object id of what `s` was last seen holding
        for step, scope, here in zip(steps, scopes, renamed):
            objects = {
                key: value.get("object_id")
                for key, value in {**(step.get("globals") or {}), **(step.get("locals") or {})}.items()
                if isinstance(value, dict) and isinstance(scope.get(key), _ObjectFields)
            }
            held = objects.get(owner, held)
            for key, object_id in objects.items():
                if object_id == held and field in scope[key]:
                    scope[name] = scope[key][field]
                    here[f"{key}.{field}"] = name
    return renamed


_SUBSCRIPTED = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*(?=\[((?:[^\[\]]|\[[^\[\]]*\])*)\](\s*\[)?)")


@lru_cache(maxsize=2048)
def _line_subscripts(text: str, language: str) -> tuple[tuple[str, str, ast.expr | None, str, bool], ...]:
    """Every `a[...]` on a line: name, index text, parsed index, how the line writes it (`""`
    only reads it, `"="` only writes it, `"+="` does both), and whether another `[` follows."""
    writes = {
        match.start(): "=" if re.search(r"\]\s*=$", match.group(0)) else "+="
        for match in _SUBSCRIPT_WRITE.finditer(text)
    }
    found = []
    # shortcut: in `a[i], a[j] = 0, 1` only a[j] counts as written; use the AST if that shows up.
    for match in _SUBSCRIPTED.finditer(text):
        name, index, table = match.groups()
        write = writes.get(match.start(), "")
        if language == "cpp":
            before = text[: match.start()].rstrip()
            if (before.endswith(">>") and "cin" in text) or (before.endswith("&") and "scanf" in text):
                write = "="
            elif before.endswith(("++", "--")):
                write = "+="
        # `a[i++]` works on a[i]; `a[++i]` does not, so it is left out.
        expression = re.sub(r"(\w)\s*(?:\+\+|--)", r"\1", index) if language == "cpp" else index
        try:
            node = None if "++" in expression or "--" in expression else ast.parse(expression.strip(), mode="eval").body
        except (SyntaxError, ValueError):
            node = None
        found.append((name, index.strip(), node, write, bool(table)))
    return tuple(found)


def _index_value(node: ast.expr | None, scope: dict[str, Any], language: str) -> int | None:
    """The integer an index expression has in this scope (`j + 1`, `n - 1 - i`, `b[i]`), or None."""
    if isinstance(node, ast.Constant):
        return node.value if _is_index(node.value) else None
    if isinstance(node, ast.Name):
        value = scope.get(node.id)
        return value if _is_index(value) else None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _index_value(node.operand, scope, language)
        return None if value is None else -value
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        values, index = scope.get(node.value.id), _index_value(node.slice, scope, language)
        if isinstance(values, list) and index is not None and 0 <= index < len(values) and _is_index(values[index]):
            return values[index]
        return None
    if not isinstance(node, ast.BinOp):
        return None
    left, right = _index_value(node.left, scope, language), _index_value(node.right, scope, language)
    if left is None or right is None:
        return None
    if isinstance(node.op, ast.Add):
        return left + right
    if isinstance(node.op, ast.Sub):
        return left - right
    if isinstance(node.op, ast.Mult):
        return left * right
    if isinstance(node.op, ast.RShift) and 0 <= right < 64:
        return left >> right
    if isinstance(node.op, ast.FloorDiv) or (isinstance(node.op, ast.Div) and language == "cpp"):
        return left // right if right else None
    if isinstance(node.op, ast.Mod):
        return left % right if right else None
    return None


def _mark_line_reads(
    model: dict[str, Any],
    step: dict[str, Any],
    scope: dict[str, Any],
    source_lines: list[str],
    language: str,
) -> None:
    """Entries the step's line reads. A graph marks the vertex and prints the entry with its
    value (`if (dis[n] == 0)` → `dis[n] = 3`); an array view gets their positions
    (`if a[j] > a[j + 1]` → j and j + 1), whatever the index variables are called."""
    renderer = model.get("renderer")
    if renderer == "merge":
        for row in model.get("rows", []):
            _mark_line_reads(row, step, scope, source_lines, language)
        return
    values = scope.get(model.get("name"))
    # `st[top]`, `q[head]`: the index variable says which entry of the container the line reads.
    first = values.offset if isinstance(values, Entries) else None
    if renderer not in {"graph", "array", "cells"} and first is None or not model.get("ready"):
        return
    subscripts = _line_subscripts(_line_text(step, source_lines, language), language)
    if renderer != "graph":
        reading = set()
        for name, _, node, write, _ in subscripts:
            if model.get("carried") or name != model.get("name") or write == "=" or not isinstance(values, (list, str)):
                continue
            index = _index_value(node, scope, language)
            if index is not None and index < 0 and language == "python" and isinstance(node, ast.UnaryOp):
                # Only a literal `a[-1]` counts from the end: in `while j >= 0 and a[j] > key`
                # j = -1 means the entry is not read at all.
                index += getattr(values, "total", None) or len(values)
            index = index - (first or 0) if index is not None else -1
            if 0 <= index < len(model.get("values") or []):
                reading.add(index)
        model["reading"] = sorted(reading)
        return
    nodes = set(model.get("nodes") or [])
    reading = []
    for name, index_text, node, write, table in subscripts:
        # `vis[v] = True` does not read vis[v]: its old value next to the picture of the new one
        # (v already ticked) said the opposite.
        if table or write or not isinstance(node, (ast.Name, ast.Constant)):
            continue
        values, index = scope.get(name), _index_value(node, scope, language)
        if not isinstance(values, list) or index is None or not 0 <= index < len(values):
            continue
        value = values[index]
        if str(index) not in nodes or not _is_single_value(value):
            continue
        entry = {"vertex": str(index), "text": f"{name}[{index_text}] = {_display_value(value, language)}"}
        if entry not in reading:
            reading.append(entry)
    model["reading"] = reading


def _is_single_value(value: Any) -> bool:
    return isinstance(value, (int, float, str, bool)) and not isinstance(value, list)


def _show_line_effects(
    steps: list[dict[str, Any]],
    final_stdout: str | None = None,
    source_lines: list[str] = (),
    language: str = "python",
) -> None:
    """Draw each step's views as they are once its highlighted line has run.

    A stop comes before its line runs, so the state recorded there misses what that line does:
    `vis[v] = true` only showed as visited one step later (the user's complaint). Each step now
    shows the next stop's state, whose `written` / `added` marks are exactly that line's writes.
    The current-line view keeps its own step, and the names either state draws stay out of Variables. `at_step` is the step drawn.
    """
    own = [(step["visualization"], step["views"]) for step in steps]
    for index, step in enumerate(steps):
        # A line that calls a user function (`mergeSort(0, n - 1)`, `head = Node(7)`) shows the
        # state entering the call: the call's own steps show its work. Showing the result there
        # drew the sorted array, then jumped back (user's choice 2026-11-23, replacing 11-19's).
        after = index + 1
        if after >= len(steps) or step.get("event") in {"exception", "stopped"}:
            continue
        # The program's output too: `cout << x` shows x on its own line, not one step later.
        step["stdout"] = steps[after]["stdout"]
        mine_auto, mine_views = own[index]
        next_auto, next_views = own[after]
        moved = _moved_by_line(step, source_lines, language)
        following = steps[after]
        moved_next = (
            _moved_by_line(following, source_lines, language)
            if following.get("function") == step.get("function")
            else set()
        )
        step["visualization"] = _after_line(mine_auto, next_auto, after, moved, moved_next)
        step["views"] = {
            view_id: _after_line(model, next_views.get(view_id, model), after, moved, moved_next)
            for view_id, model in mine_views.items()
        }
    if final_stdout is not None and steps:
        steps[-1]["stdout"] = final_stdout


def _moved_by_line(step: dict[str, Any], source_lines: list[str], language: str) -> set[str]:
    """Single values the step's own line changes. Python stops on every line, so that is every
    change up to the frame's next stop; C++ also runs a loop's `cc++` before it, which is not
    the line's."""
    usage = step.get("usage") or {}
    moved = {*usage.get("next", {}), *usage.get("appearing", {})}
    line = step.get("line")
    if language != "cpp" or not isinstance(line, int) or not 0 < line <= len(source_lines):
        return moved
    from .cpp_runner import _may_write  # cpp_runner imports this module

    return {name for name in moved if _may_write(source_lines[line - 1], name)}


def _after_line(
    mine: dict[str, Any],
    after: dict[str, Any],
    after_index: int,
    moved: set[str] = frozenset(),
    moved_next: set[str] = frozenset(),
) -> dict[str, Any]:
    if mine.get("renderer") == "execution" or after.get("renderer") != mine.get("renderer"):
        return mine
    shown = {**after, "at_step": after_index}
    # `c = ma[0]` then `r = ma[1]`: after the first line (new c, old r) is a cell nobody is at.
    half_moved = any(
        len(moved & set(pair)) == 1 and (set(pair) - moved) & moved_next for pair in mine.get("pairs", ())
    )
    if mine.get("renderer") == "grid" and mine.get("ready") and (half_moved or not moved & set(mine.get("uses", ()))):
        # `a[rr][cc] += num` works on the cell rr, cc hold now, not the one after C++'s `cc++`.
        shown["active"], shown["coordinates"] = mine.get("active", []), mine.get("coordinates", [])
    if mine.get("renderer") in {"array", "cells"}:
        shown.update(_own_indexes(mine, after, moved))
    if mine.get("renderer") == "merge" and mine.get("ready") and after.get("ready"):
        own = {row["name"]: row for row in mine["rows"]}
        shown["rows"] = [{**row, **_own_indexes(own.get(row["name"], {}), row, moved)} for row in after["rows"]]
    if mine.get("renderer") in {"graph", "stack", "queue", "linked_list"}:
        # What the line reads (`dis[n]`, `q.front()`) is read before it runs, so it is this step's.
        shown["reading"] = mine.get("reading", [])
        if mine.get("renderer") == "linked_list":
            # `head = head->next` reads a node no variable reaches afterwards: it is not drawn.
            shown["reading"] = [node for node in shown["reading"] if node in after.get("values", {})]
    if mine.get("container") and after.get("container"):
        shown["container"] = {**after["container"], "reading": mine["container"].get("reading", [])}
    uses = [*after.get("uses", []), *mine.get("uses", [])]
    if uses:
        shown["uses"] = list(dict.fromkeys(uses))
    return shown


def _own_indexes(mine: dict[str, Any], after: dict[str, Any], moved: set[str]) -> dict[str, Any]:
    """What an array view keeps from the step itself while it draws the values after its line:
    the entries the line reads, and every index variable the line does not move (C++ runs `j++`
    before the next stop, so `swap(a[j], a[j + 1])` put j one entry too far)."""
    if not after.get("ready") or mine.get("name") != after.get("name"):
        return {"reading": []}
    size = len(after["values"])
    kept: dict[str, Any] = {"reading": [index for index in mine.get("reading", []) if index < size]}
    if not mine.get("carried") and not after.get("carried"):
        for key in ("markers", "beyond"):
            entries = [
                *(entry for entry in mine.get(key, []) if entry["label"] not in moved),
                *(entry for entry in after.get(key, []) if entry["label"] in moved),
            ]
            kept[key] = sorted((entry for entry in entries if key == "beyond" or entry["index"] < size), key=lambda entry: entry["label"])
    return kept


def _orient_graphs(steps: list[dict[str, Any]]) -> None:
    """Guess once per trace whether each graph is directed; keep every stored edge.

    An undirected adjacency list stores every edge both ways (`adj[a].push_back(b)` and
    `adj[b].push_back(a)`); a directed one (`adj[a].push_back({b, c})` only) does not. The
    fullest state of the graph decides, since an edge is half-stored between its two pushes.
    A directed graph can happen to be symmetric (1→2 and 2→1 both given), so this is only a
    guess: `edges` keeps every stored edge and `undirected` lists the ones to draw (each pair
    once) when the graph is read as undirected; the view lets the user switch.
    Parallel edges (`1 → 3` twice) are kept: the view bends them apart.
    """
    models = []
    seen: set[int] = set()
    for step in steps:
        for model in (step.get("visualization"), *(step.get("views") or {}).values()):
            if (
                isinstance(model, dict)
                and model.get("renderer") == "graph"
                and model.get("ready")
                and id(model) not in seen
            ):
                seen.add(id(model))
                models.append(model)
    fullest: dict[str, list[dict[str, str]]] = {}
    for model in models:
        name = str(model.get("name"))
        if len(model.get("edges") or []) >= len(fullest.get(name, [])):
            fullest[name] = model.get("edges") or []
    directed = {name: not _symmetric(edges) for name, edges in fullest.items() if edges}
    for model in models:
        name = str(model.get("name"))
        if name not in directed:
            continue
        model["directed"] = directed[name]
        model["undirected"] = _undirected_edges(model.get("edges") or [])


def _edge_key(edge: dict[str, str], reverse: bool = False) -> tuple[str, str]:
    return (edge["target"], edge["source"]) if reverse else (edge["source"], edge["target"])


def _symmetric(edges: list[dict[str, str]]) -> bool:
    counts: dict[tuple[str, str], int] = {}
    for edge in edges:
        counts[_edge_key(edge)] = counts.get(_edge_key(edge), 0) + 1
    return all(counts.get((target, source), 0) == count for (source, target), count in counts.items())


def _undirected_edges(edges: list[dict[str, str]]) -> list[int]:
    """Positions of the edges an undirected drawing keeps: each stored pair `a → b`, `b → a`
    once; two edges between the same vertices stay two."""
    pending: dict[tuple[str, str, Any], int] = {}
    kept = []
    for position, edge in enumerate(edges):
        reverse = _edge_key(edge, reverse=True)
        if pending.get(reverse):
            pending[reverse] -= 1
            continue
        pending[_edge_key(edge)] = pending.get(_edge_key(edge), 0) + 1
        kept.append(position)
    return kept



GENERIC_ARRAY_PROFILES =("Comparison-based array algorithm", "Array iteration")
_SUBSCRIPT_WRITE = re.compile(
    r"\b([A-Za-z_]\w*)\s*(?:\[(?:[^\[\]]|\[[^\[\]]*\])*\]\s*)+"
    r"(?:(?:[-+*/%^|&]|//|<<|>>|\*\*)?=(?!=)|\+\+|--)"
)



_SUBSCRIPT = re.compile(r"\b([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*(?=[\]+\-*/%])")


def _subscripts(source: str) -> frozenset[tuple[str, str]]:
    """`(a, i)` for each `a[i]`, `a[i+1]`, `pairs[l][0]` in the source."""
    return frozenset((match.group(1), match.group(2)) for match in _SUBSCRIPT.finditer(source))


_CELL_SUBSCRIPT = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*\[\s*([A-Za-z_]\w*)\s*\]")
# `r, c = q.popleft()`: the cell taken out of the queue, often only used as `r + dr`.
_CELL_POP = re.compile(
    r"(?:^|[:;])[ \t]*\(?[ \t]*([A-Za-z_]\w*)[ \t]*,[ \t]*([A-Za-z_]\w*)[ \t]*\)?[ \t]*=[ \t]*([A-Za-z_]\w*)"
    r"(?:\.(?:popleft\(\)|pop\((?:0|-1)?\))|\[\w+\])[ \t]*(?=$|[;#])",
    re.MULTILINE,
)


def _cell_subscripts(source: str) -> tuple[tuple[str, str, str], ...]:
    """`(a, rr, cc)` for each `a[rr][cc]` in the source, first seen first."""
    return tuple(dict.fromkeys(match.groups() for match in _CELL_SUBSCRIPT.finditer(source)))


def _popped_cells(source: str) -> tuple[tuple[str, str, str], ...]:
    """`(q, r, c)` for each `r, c = q.popleft()` or `r, c = q[head]`."""
    return tuple(dict.fromkeys((match.group(3), match.group(1), match.group(2)) for match in _CELL_POP.finditer(source)))


def _cpp_popped_cells(source: str) -> tuple[tuple[str, str, str], ...]:
    """`(q, x, y)` for `auto [x, y] = q.front()`, and for `x = p.first, y = p.second` with p the front."""
    fronts: dict[str, str] = {}  # `p` of `pair<int, int> p = q.front()` → q
    firsts: dict[str, str] = {}
    cells = []

    def queue_of(node: ast.expr) -> str | None:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"front", "top", "back"}:
            return getattr(node.func.value, "id", None)
        return fronts.get(getattr(node, "id", ""))

    assignments = [node for node in ast.walk(cpp_outline(source)) if isinstance(node, ast.Assign)]
    for node in sorted(assignments, key=lambda node: node.lineno):
        target, value = node.targets[0], node.value
        if isinstance(target, ast.Tuple) and len(target.elts) == 2 and queue_of(value):
            cells.append((queue_of(value), *(getattr(name, "id", "") for name in target.elts)))
        elif isinstance(target, ast.Name) and isinstance(value, ast.Attribute) and (queue := queue_of(value.value)):
            if value.attr == "first":
                firsts[queue] = target.id
            elif value.attr == "second" and queue in firsts:
                cells.append((queue, firsts[queue], target.id))
        elif isinstance(target, ast.Name) and queue_of(value):
            fronts[target.id] = queue_of(value)
    return tuple(dict.fromkeys(cells))


def _with_focus(profile: AlgorithmProfile, source: str, language: str) -> AlgorithmProfile:
    """Point a generic array profile at the array its loops write, not the input."""
    focus = _loop_written_arrays(source, language) if profile.name in GENERIC_ARRAY_PROFILES else ()
    return replace(profile, focus=focus) if focus else profile


# `t[r][c]`, with a column that is not always the same one (`pairs[i][0]`).
_BY_COLUMN = re.compile(r"\b([A-Za-z_]\w*)\s*\[(?:[^\[\]]|\[[^\[\]]*\])*\]\s*\[(?!\s*-?\d+\s*\])")
_DIRECTION_NAMES = frozenset({"dirs", "dir", "directions", "direction", "delta", "deltas", "moves", "steps"})


def _is_ragged(value: Any) -> bool:
    """A list of lists, whose rows may differ in length (Pascal's triangle)."""
    return type(value) is list and any(value) and all(type(row) is list and not any(isinstance(cell, (list, dict)) for cell in row) for row in value)


def _with_table(
    profile: AlgorithmProfile, source: str, language: str, scopes: list[dict[str, Any]], uses: dict[str, str]
) -> AlgorithmProfile:
    """Draw the table the loops fill (transposing `m` into `t` draws `t`), or the one they only
    read: a row of it (`for row in t`) is a list too, which alone looks like an array program."""
    if profile.kind not in ({"matrix_processing"} if language == "cpp" else {"matrix_processing", "sorting", "array_processing"}):
        return profile
    by_column = set(_BY_COLUMN.findall(source))
    tables: dict[str, None] = {}
    lists: set[str] = set()
    for scope in scopes:
        for name, value in scope.items():
            if name in tables or name in lists or not isinstance(value, list):
                continue
            if _is_numeric_array(value) and not _is_ragged(value) or _is_bool_list(value):
                lists.add(name)
            elif _is_ragged(value) and uses.get(name) not in {"neighbours", "matrix"} and name.lower() not in FRONTIER_NAMES | _DIRECTION_NAMES | {"vis", "visited", "seen"}:
                # Rows of two are (value, label) pairs unless the code reads them as `t[r][c]`.
                if name in by_column or max(map(len, value)) >= 3:
                    tables[name] = None
    filled = filled_in_loops(source, language)
    indexed = _loop_written_arrays(source, language)
    first = next((name for name in filled if name in tables or (name in lists and name in indexed)), None)
    if first in tables:
        focus = tuple(name for name in filled if name in tables)
    elif first is None and tables and profile.kind != "matrix_processing":
        # `a.sort()` is about `a`, unless `a` was collected from the table or is a row of it.
        ordered = {name for pair in re.findall(r"\b(\w+)\s*\.\s*sort\s*\(|\bsorted\s*\(\s*(\w+)", source) for name in pair}
        if any(name in lists and name not in filled and not re.search(rf"\bfor\b[^:\n]*\b{name}\b[^:\n]*\bin\b", source) for name in ordered):
            return profile
        focus = tuple(tables)
    else:
        return profile
    return replace(
        profile, kind="matrix_processing", name="Matrix processing", renderer="grid", confidence=0.7,
        evidence=("2D state", "indexed matrix access"), focus=focus,
    )


def _loop_written_arrays(source: str, language: str) -> tuple[str, ...]:
    if language == "cpp":
        from .cpp_source import strip_code

        source = strip_code(source)
    loops = loop_ranges(source, language)
    depth_of: dict[str, int] = {}
    for line_number, line in enumerate(source.split("\n"), start=1):
        if language != "cpp":
            line = line.split("#", 1)[0]
        depth = sum(loop.first_line <= line_number <= loop.last_line for loop in loops)
        if not depth:
            continue
        for match in _SUBSCRIPT_WRITE.finditer(line):
            name = match.group(1)
            depth_of[name] = max(depth_of.get(name, 0), depth)
    return tuple(sorted(depth_of, key=lambda name: -depth_of[name]))


def _choice_plan(
    choice: dict[str, Any],
    scopes: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
    uses: dict[str, str],
) -> dict[str, Any]:
    """What a picked algorithm draws: its main renderer and variable, the container drawn
    above a graph (BFS queue, DFS stack) and the per-vertex array (BFS distance)."""
    algorithm = choice["algorithm"]
    label, slots = CHOICES[algorithm]
    picked = {slot: str((choice.get("variables") or {}).get(slot) or "") for slot in slots}
    plan: dict[str, Any] = {
        "label": label,
        "variables": _unique_names(picked[slot] for slot in slots),  # one dict may fill two slots
        "companion": None,
        "labels": None,
        # Graph algorithms: the arrays that tick visited cells and hold distances, and the
        # queue or stack whose cells get the dashed frontier box; "" draws none of it.
        "visited": picked.get("visited", ""),
        "distance": picked.get("distance", ""),
        "frontier": picked.get("queue") or picked.get("stack") or "",
        "current": picked.get("current", ""),
    }

    def values(name: str) -> list[Any]:
        return [scope[name] for scope in scopes if name in scope]

    if algorithm in {"array", "sorting"}:
        name = picked["array"]
        # Characters (approved 2026-11-18) and number tables whose rows never differ in length
        # (2026-11-19): a plain grid with indexes. A char map being read has a short last row.
        filled = [value for value in values(name) if value]
        if any(_is_char_grid(value) for value in filled) or (filled and all(_is_grid(value) for value in filled)):
            return {**plan, "renderer": "grid", "name": name, "plain": True}
        if any(isinstance(value, str) for value in values(name)):
            return {**plan, "renderer": "cells", "name": name}
        numeric = any(_numeric_array_projection(value) is not None for value in values(name))
        # A list of words or pairs cannot be bars; its cells still show it.
        renderer = "cells" if not numeric and any(isinstance(value, list) for value in values(name)) else "array"
        return {**plan, "renderer": renderer, "name": name}
    if algorithm in {"stack", "queue"}:
        return {**plan, "renderer": algorithm, "name": picked[algorithm]}
    if algorithm == "linked_list":
        return {**plan, "renderer": "linked_list", "name": picked["node"]}
    if algorithm == "recursion":
        has_tree = any(view["renderer"] == "recursion_tree" for view in catalog)
        return {**plan, "renderer": "recursion_tree", "name": "recursion" if has_tree else ""}
    name = picked["graph"]
    adjacency = any(_is_adjacency(value, name, uses.get(_last_part(name))) for value in values(name))
    renderer = "grid" if not adjacency and any(_is_grid(value) for value in values(name)) else "graph"
    if picked.get("queue"):
        plan["companion"] = ("queue", picked["queue"])
    elif picked.get("stack"):
        plan["companion"] = ("stack", picked["stack"])
    if picked.get("distance"):
        plan["labels"] = picked["distance"]
    return {**plan, "renderer": renderer, "name": name}


def _chosen_model(
    plan: dict[str, Any],
    profile: AlgorithmProfile,
    scope: dict[str, Any],
    step: dict[str, Any],
    recursion_state: dict[str, Any] | None,
    language: str,
    extents: dict[str, tuple[int, int]],
    line_text: str,
) -> dict[str, Any]:
    renderer, name = plan["renderer"], plan["name"]
    if not name:
        return {"renderer": renderer, "ready": False}
    picks = {key: plan.get(key, "") for key in ("visited", "distance", "frontier", "current")}
    if renderer == "graph":
        return _graph_visualization(scope, name, plan["labels"], picks, dict(profile.reached_rules), profile.neighbour_loops, profile)
    if renderer == "grid":
        model = _grid_visualization(scope, step, name, extents, dict(profile.reached_rules), picks, profile.cell_subscripts, profile.land, profile)
        if plan.get("plain") and model.get("ready"):
            # Characters being simulated, not a maze: `#` is a character, and cells carry indexes.
            model.update(walls=[], plain=True)
        return model
    if renderer == "recursion_tree":
        if recursion_state is None:
            return {"renderer": renderer, "ready": False}
        return {"renderer": renderer, "ready": True, **recursion_state}
    if renderer == "merge":
        return _merge_visualization(plan, profile, scope, step, extents, recursion_state, language)
    view = {"renderer": renderer, "variable": name}
    return _view_model(view, profile, scope, step, recursion_state, language, extents, line_text)


# `result.append(left[i])`: a list filled from another one, entry by entry.
_MERGE_PUSH = re.compile(r"\b(\w+)\s*\.\s*(?:append|push_back|emplace_back)\s*\(\s*(\w+)\s*\[\s*(\w+)\s*\]\s*\)")


def _holds_words(scopes: list[dict[str, Any]], name: str) -> bool:
    values = [scope[name] for scope in scopes if scope.get(name)]
    return bool(values) and all(isinstance(value, list) and all(isinstance(item, str) for item in value) for value in values)


def _merge_pattern(source: str) -> dict[str, Any] | None:
    """The list a merge fills and the two it takes from, each with its index (`left`, `i`)."""
    parts: dict[str, dict[str, str]] = {}
    for target, name, index in _MERGE_PUSH.findall(source):
        if name != target:
            parts.setdefault(target, {}).setdefault(name, index)
    for target, sources in parts.items():
        if len(sources) >= 2:
            return {"into": target, "parts": list(sources.items())[:2]}
    return None


def _merge_visualization(
    plan: dict[str, Any],
    profile: AlgorithmProfile,
    scope: dict[str, Any],
    step: dict[str, Any],
    extents: dict[str, tuple[int, int]],
    recursion_state: dict[str, Any] | None,
    language: str,
) -> dict[str, Any]:
    """The two halves being merged and the list they go into, one row of bars or cells each; before both
    halves exist, the picked array of this call alone. Entries a half has already given to the
    merged list (below its index) are `done`."""
    if plan["quick"]:
        return _quick_visualization(plan, profile, scope, step, extents, recursion_state, language)
    merge = plan["merge"]
    merging = all(isinstance(scope.get(name), list) for name, _ in merge["parts"])
    if merging:
        rows = [*merge["parts"], (merge["into"], None)]
        plan["merged"] = True
    elif plan.get("merged") and step.get("function") in {"<module>", "main"}:
        # Back outside the sort: the last merge (the sorted list) stays, as last known state.
        return {"renderer": "merge", "ready": False}
    else:
        rows = [(plan["name"], None)]
    models = []
    for name, index in rows:
        if plan["row_renderer"] == "cells":
            row = _cells_visualization(scope, profile, name, language, extents)
        else:
            row = _array_visualization(scope, profile, name, extents)
        if not row.get("ready"):
            continue
        if merging:
            # `mid` splits `a`; on the halves and the merged list only their own indexes mark.
            row["markers"] = [marker for marker in row.get("markers", []) if (name, marker["label"]) in profile.subscripts]
            row["beyond"] = [entry for entry in row.get("beyond", []) if (name, entry["label"]) in profile.subscripts]
            row["uses"] = _unique_names([name, *(item["label"] for item in [*row["markers"], *row["beyond"]])])
        position = scope.get(index) if index else None
        if isinstance(position, int) and not isinstance(position, bool) and row.get("values"):
            row["done"] = list(range(min(max(position, 0), len(row["values"]))))
            row["done_into"] = merge["into"]
        models.append(row)
    if not models:
        return {"renderer": "merge", "ready": False}
    model = {
        "renderer": "merge",
        "ready": True,
        "name": plan["name"],
        "rows": models,
        "uses": _unique_names([name for row in models for name in row.get("uses", [row["name"]])]),
    }
    return _with_call(model, plan, recursion_state)


def _with_call(model: dict[str, Any], plan: dict[str, Any], recursion_state: dict[str, Any] | None) -> dict[str, Any]:
    label = (plan.get("call_labels") or {}).get((recursion_state or {}).get("current"))
    return {**model, "call": label} if label else model


def _quick_visualization(
    plan: dict[str, Any],
    profile: AlgorithmProfile,
    scope: dict[str, Any],
    step: dict[str, Any],
    extents: dict[str, tuple[int, int]],
    recursion_state: dict[str, Any] | None,
    language: str,
) -> dict[str, Any]:
    """`small`, `p` and `big` side by side, as the call joins them, each entry named after its part
    (`groups`); the list of this call before it is split."""
    parts = plan["quick"]["parts"]
    inside = step.get("function") == plan["quick"]["function"]
    whole = plan["quick"]["whole"] if inside and plan["quick"]["whole"] in scope else plan["name"]
    held = [scope.get(name) for name in parts]
    split = inside and isinstance(held[0], list) and held[1] is not None and isinstance(held[2], list)
    if split:
        entries = [(part, item) for part, value in zip(parts, held) for item in (value if isinstance(value, list) else [value])]
        whole = f"{parts[0]} + {parts[1] if isinstance(held[1], list) else f'[{parts[1]}]'} + {parts[2]}"
        scope, extents = {whole: [item for _, item in entries]}, {}
    if plan["row_renderer"] == "cells":
        row = _cells_visualization(scope, profile, whole, language, extents)
    else:
        row = _array_visualization(scope, profile, whole, extents)
    if not row.get("ready"):
        return {"renderer": "merge", "ready": False}
    if split:
        row.update(uses=list(parts), groups=[part for part, _ in entries], pivot=parts[1])
    return _with_call({"renderer": "merge", "ready": True, "name": plan["name"], "rows": [row], "uses": row["uses"]}, plan, recursion_state)


def _chosen_companion(plan: dict[str, Any], scope: dict[str, Any], line_text: str, language: str) -> dict[str, Any] | None:
    if not plan["companion"]:
        return None
    kind, name = plan["companion"]
    if not isinstance(scope.get(name), (list, str)):
        return None
    return container_model(kind, name, scope[name], line_text, language)


def _choice_drawn(plan: dict[str, Any], steps: list[dict[str, Any]]) -> bool:
    """Whether the picked variable is drawn at some step. A linked list draws every chain, so
    there the picked pointer must be one of its labels."""
    if plan["renderer"] == "linked_list":
        return any(plan["name"] in step["visualization"].get("uses", []) for step in steps if step["visualization"].get("ready"))
    return any(step["visualization"].get("ready") for step in steps)


AUTO_VIEW = "auto"
# Lists of pairs under these names record visits, and these tables hold values, not edges.
NOT_A_GRAPH_NAMES = frozenset({
    "vis", "visited", "seen", "used", "done",
    "dp", "memo", "dist", "dis", "d", "cnt", "cost", "pre", "pref", "prefix", "ps", "sum", "sums",
    "up", "anc", "lift", "jump", "sp",
})
# Arrays that record which cells/vertices a search has reached.
VISITED_LIKE_NAMES = frozenset(
    {"vis", "visited", "seen", "par", "parent", "back", "mov", "move", "moves", "from", "pre", "prev", "dist", "dis"}
)
# Same-shaped grids that mark a cell as reached when they hold anything for it.
REACHED_GRID_NAMES = ("mov", "move", "moves", "back", "from", "pre", "prev", "par", "parent", "dist", "dis", "d", "step", "steps")
FRONTIER_NAMES = frozenset({"q", "queue", "que", "pq", "st", "stack", "frontier", "dq"})
MAX_VIEW_VARIABLES = 6
_VARIABLE_RENDERERS = ("grid", "array", "cells", "graph", "stack", "queue", "linked_list")


def _view_catalog(
    scopes: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    requested: set[str] | None = None,
    kinds: dict[str, str] | None = None,
    uses: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """List every (renderer, variable) pair whose data shape appears somewhere in the trace.

    All of them can be picked, but only the first `MAX_VIEW_VARIABLES` per renderer (and any
    `requested` by id) are computed for every step; the rest are `pending`, and picking one
    runs the program again asking for it (`DebugRequest.views`), so a seventh array is
    reachable without every trace paying for every view.
    """
    found: dict[str, list[str]] = {renderer: [] for renderer in _VARIABLE_RENDERERS}

    def add(renderer: str, name: str) -> None:
        if name not in found[renderer]:
            found[renderer].append(name)

    for scope in scopes:
        for name, value in scope.items():
            if name.startswith("__"):
                continue
            if _is_grid(value):
                add("grid", name)
            # Any list can be shown as a row of cells; rows of a grid show as compact lists.
            if isinstance(value, list) and value:
                add("cells", name)
            if _numeric_array_projection(value) is not None:
                add("array", name)
            if _is_adjacency(value, name, (uses or {}).get(name)):
                add("graph", name)
            if isinstance(value, list) and name in (kinds or {}):
                add(kinds[name], name)
            if _links_on(value) and found["linked_list"] in ([], ["self"]) and name != "self":
                # One view draws every chain, labelled with all its pointer variables; it is named
                # after the first real variable (`head`), `self` only when nothing else points.
                found["linked_list"] = [name]
            elif _links_on(value) and not found["linked_list"]:
                add("linked_list", name)

    catalog = []
    for renderer in _VARIABLE_RENDERERS:
        for position, name in enumerate(found[renderer]):
            view_id = f"{renderer}:{name}"
            view = {"id": view_id, "renderer": renderer, "variable": name}
            if position >= MAX_VIEW_VARIABLES and view_id not in (requested or set()):
                view["pending"] = True
            catalog.append(view)
    if any(len(step.get("stack") or []) >= 2 for step in steps):
        catalog.append({"id": "recursion_tree", "renderer": "recursion_tree", "variable": None})
        catalog.append({"id": "call_tree", "renderer": "call_tree", "variable": None})
    catalog.append({"id": "execution", "renderer": "execution", "variable": None})
    return catalog


def _links_on(value: Any) -> bool:
    """An object with a field that points at the next node, or at nothing yet."""
    link = link_field(value) if isinstance(value, _ObjectFields) else None
    return link is not None and not isinstance(value[link], (int, float, str))


def _last_part(name: str) -> str:
    """`s.items` -> `items`."""
    return name.rpartition(".")[2]


def _view_model(
    view: dict[str, Any],
    profile: AlgorithmProfile,
    scope: dict[str, Any],
    step: dict[str, Any],
    recursion_state: dict[str, Any] | None,
    language: str,
    extents: dict[str, tuple[int, int]] | None = None,
    line_text: str = "",
    picks: dict[str, str] | None = None,
) -> dict[str, Any]:
    renderer, name = view["renderer"], view["variable"]
    if renderer == "grid":
        return _grid_visualization(scope, step, name, extents, dict(profile.reached_rules), picks, profile.cell_subscripts, profile.land, profile)
    if renderer == "array":
        return _array_visualization(scope, profile, name, extents)
    if renderer == "cells":
        return _cells_visualization(scope, profile, name, language, extents)
    if renderer == "graph":
        return _graph_visualization(scope, name, None, picks, dict(profile.reached_rules), profile.neighbour_loops, profile)
    if renderer in {"stack", "queue"}:
        return container_model(renderer, name, scope.get(name), line_text, language)
    if renderer == "linked_list":
        return linked_list_model(step, line_text, language, profile.list_pointers)
    if renderer == "recursion_tree":
        return {"renderer": "recursion_tree", **(recursion_state or {"current": None, "uses": []})}
    if renderer == "call_tree":
        return _call_tree_visualization(step)
    return _execution_visualization(step)


def _carry(
    key: str,
    visualization: dict[str, Any],
    last_ready: dict[str, dict[str, Any]],
    step: dict[str, Any],
    ending: dict[str, Any] | bool | None = None,
) -> dict[str, Any]:
    """Keep showing a view's last ready state while its data is out of scope. `ending` is the
    view one step earlier when this step only leaves the same call: that state is the current one."""
    if visualization.get("ready"):
        last_ready[key] = visualization
        return visualization
    if key not in last_ready:
        return visualization
    carried = dict(last_ready[key])
    if not ending or ending.get("carried"):
        carried["carried"] = True
    # Carried state was drawn from an earlier scope, so it hides no current variables.
    carried["uses"] = []
    carried["written"] = []
    carried.pop("added", None)
    carried["event"] = step.get("event")
    renderer = carried.get("renderer")
    if renderer == "grid":
        carried["active"] = []
        carried["frontier"] = []
    elif renderer in {"array", "cells"}:
        carried["markers"] = []
    elif renderer == "graph":
        carried["current"] = None
    elif renderer in {"stack", "queue", "linked_list"}:
        carried["reading"] = []
    elif renderer == "merge":
        carried["rows"] = [{**row, "markers": [], "written": [], "added": [], "carried": True} for row in carried["rows"]]
    carried.pop("container", None)
    return carried


def _frame_keys(steps: list[dict[str, Any]], recursion_steps: list[dict[str, Any]]) -> list[Any]:
    """One key per step that changes whenever the step runs in another call.

    The recursion tree's node tells sibling calls at one depth apart (C++ `fib(n-1) + fib(n-2)`
    goes from one call's last stop straight to the next one's first); without it, the depth.
    """
    return [
        (recursion_steps[index].get("current") if recursion_steps else None, int(step.get("depth", len(step.get("stack") or []))))
        for index, step in enumerate(steps)
    ]


def _moved_local(model: dict[str, Any], step: dict[str, Any], previous_step: dict[str, Any], other_frame: bool) -> bool:
    """Whether the model's variable is a function local and this step runs in another call."""
    name = model.get("name")
    return other_frame and any(
        name in (candidate.get("locals") or {}) and candidate.get("function") != "<module>"
        for candidate in (step, previous_step)
    )


def _mark_sorting(model: dict[str, Any], step: dict[str, Any]) -> None:
    """The drawn list is being sorted (`a.sort(key=f)` runs `f`): it shows what it held before."""
    value = {**(step.get("globals") or {}), **(step.get("locals") or {})}.get(model.get("name") or "")
    if isinstance(value, dict) and value.get("sorting"):
        model["sorting"] = True


def _mark_writes(
    model: dict[str, Any],
    previous: dict[str, Any] | None,
    scope: dict[str, Any],
    previous_scope: dict[str, Any] | None,
    other_call: bool = False,
) -> None:
    """Record which entries changed since the previous step (written, as opposed to read).

    Entries a container gained at its end (a push) are `added`, not written; the step whose
    line pushed them draws them blue (`_show_line_effects`), and the next one draws them plain.
    A queue that lost its front (`q.pop()`) is compared after that shift, so the entries that
    only moved down are not marked either.
    """
    renderer = model.get("renderer")
    if renderer == "merge":
        # Row by row, each against the same list in the previous step.
        same = previous is not None and previous.get("renderer") == "merge" and not other_call and not model.get("carried")
        old_rows = {row["name"]: row for row in previous.get("rows", [])} if same else {}
        for row in model.get("rows", []):
            _mark_writes(row, old_rows.get(row["name"]), scope, previous_scope)
        return
    if renderer not in {"grid", "array", "cells", "stack", "queue", "linked_list"}:
        return
    if "groups" in model:
        # `small` growing by one moves everything after it: nothing there was written.
        model["written"] = []
        return
    if renderer == "linked_list":
        # Nodes by identity: a new node is `added` (the first one too), a changed value written.
        if not model.get("ready") or model.get("carried"):
            model["written"] = []
            return
        old = previous.get("values", {}) if previous and previous.get("ready") else {}
        model["added"] = [node for node in model["values"] if node not in old]
        model["written"] = [node for node, text in model["values"].items() if node in old and old[node] != text]
        return
    comparable = (
        model.get("ready")
        and not other_call
        and not model.get("carried")
        and previous is not None
        and previous.get("ready")
        and previous.get("name") == model.get("name")
    )
    if not comparable:
        model["written"] = []
        return
    if renderer == "grid":
        old_rows = previous["rows"]
        model["written"] = [
            {"row": row_index, "column": column_index}
            for row_index, row in enumerate(model["rows"])
            for column_index, cell in enumerate(row)
            if row_index < len(old_rows)
            and column_index < len(old_rows[row_index])
            and old_rows[row_index][column_index] != cell
        ]
        return
    old_values = previous["values"]
    values = model["values"]
    # Only a container whose real length changed can have gained or lost entries; a fixed C++
    # array keeps its length, and its drawn length (cut at the last used entry) says nothing.
    raw = scope.get(model["name"])
    old_raw = (previous_scope or {}).get(model["name"])
    # A string grows and shrinks like a list (`s += 'x'` is a push).
    if not (isinstance(raw, (list, str)) and isinstance(old_raw, (list, str)) and len(raw) != len(old_raw)) or model.get("truncated"):
        changed = [
            index for index, value in enumerate(values) if index >= len(old_values) or old_values[index] != value
        ]
        # `st[top] = x` fills the place `top += 1` just took: that is the push.
        model["added" if isinstance(raw, Entries) else "written"] = changed
        model.setdefault("written", [])
        return
    removed = front_removed(old_raw, raw)
    if removed or values[: len(old_values)] == old_values:
        model["written"] = []
        model["added"] = list(range(max(len(old_values) - removed, 0), len(values)))
        return
    model["written"] = [
        index for index, value in enumerate(values) if index >= len(old_values) or old_values[index] != value
    ]


_INFINITY_SPELLINGS = re.compile(
    r"\b(?:INF|inf|oo|INFINITY|LLINF|INT_MAX|LLONG_MAX|LONG_MAX|INT64_MAX)\b"
    r"|0x3[fF]3[fF]3[fF]3[fF]|\b1e(?:9|18|15|17)\b|10\s*\*\*\s*(?:9|18)|float\(\s*['\"]inf['\"]\s*\)|math\.inf"
)


def _mark_infinite(model: dict[str, Any], sentinels: dict[str, set[Any]], spells_infinity: bool) -> None:
    """Entries holding an "infinity" placeholder (`INF = 1e9` in a dp or dist array).

    Needs three pieces of evidence, so ordinary large numbers (`prices = [1e9, 1e9, 3]`) stay
    numbers: the code spells an infinity (`INF`, `LLONG_MAX`, `1e18`, `0x3f3f3f3f`), the value is
    a usual INF constant, and at some step it was every nonzero entry of the array, at least two
    (`[INF] * n`, `dist(n + 1, LLONG_MAX)`, a fill loop still running). Once known it stays known.
    Bars draw these apart instead of letting 10^9 flatten every real value.
    """
    if model.get("renderer") != "array" or not model.get("ready"):
        return
    values = model.get("values") or []
    known = sentinels.setdefault(str(model.get("name")), set())
    nonzero = [value for value in values if value != 0]
    if spells_infinity and len(nonzero) >= 2 and len(set(nonzero)) == 1 and _is_infinity(nonzero[0]):
        known.add(nonzero[0])
    infinite = [index for index, value in enumerate(values) if value in known or value == float("inf")]
    if infinite:
        model["infinite"] = infinite


def _graph_profile(identifiers: set[str], recursive: str | None) -> AlgorithmProfile:
    if "priority_queue" in identifiers:
        name, kind = "Graph search", "graph_search"
    elif "queue" in identifiers and identifiers & {"indeg", "indegree", "in_degree", "deg"}:
        name, kind = "Topological order · BFS", "topological_sort"
    elif "queue" in identifiers:
        name, kind = "Breadth-first search", "bfs"
    elif recursive:
        name, kind = "Depth-first search · recursive", "dfs"
    else:
        name, kind = "Depth-first search · iterative", "dfs"
    return AlgorithmProfile(
        kind,
        name,
        "graph",
        0.9,
        ("adjacency structure", "visited/parent state", "traversal frontier"),
    )


def _calls_itself(code: str, name: str) -> bool:
    """True when a call to `name` appears inside the body of `name` itself."""
    for definition in re.finditer(rf"\b{re.escape(name)}\s*\([^;{{}}]*\)\s*(?:const\s*)?\{{", code):
        depth = 0
        for position in range(definition.end() - 1, len(code)):
            if code[position] == "{":
                depth += 1
            elif code[position] == "}":
                depth -= 1
                if depth == 0:
                    body = code[definition.end() : position]
                    if re.search(rf"(?<![\w.]){re.escape(name)}\s*\(", body):
                        return True
                    break
    return False


def _classify_cpp(source: str, shapes: set[str]) -> AlgorithmProfile:
    identifiers = {name.lower() for name in re.findall(r"\b[A-Za-z_]\w*\b", source)}
    compact = re.sub(r"//.*?$|/\*.*?\*/", " ", source, flags=re.MULTILINE | re.DOTALL)
    loop_count = len(re.findall(r"\b(?:for|while)\s*\(", compact))
    has_visited = bool(identifiers & VISITED_LIKE_NAMES)
    has_frontier = bool(identifiers & {"stack", "queue", "frontier", "priority_queue", "deque", "pq"})
    has_directions = bool(identifiers & {"dirs", "directions", "dx", "dy", "dc", "dr"})
    function_names = re.findall(
        r"\b(?:int|long|void|bool|double|float|string|auto)\s+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{",
        compact,
    )
    recursive = next(
        (name for name in function_names if name != "main" and _calls_itself(compact, name)),
        None,
    )

    # Tree and graph code (a real adjacency list plus a traversal) is drawn as a graph even
    # when it also keeps dp/dist arrays or a queue of pairs: the structure is what the
    # student needs to see.
    if "adjacency_list" in shapes and (has_visited or has_frontier or recursive):
        return _graph_profile(identifiers, recursive)

    # A queue plus direction arrays is a grid search even when the distance table (`d`) is
    # the only visited state.
    if ("grid" in shapes or "matrix" in shapes) and (
        (has_visited and (has_frontier or has_directions)) or (has_frontier and has_directions)
    ):
        strategy = "BFS" if "queue" in identifiers else "DFS / stack traversal"
        return AlgorithmProfile(
            "grid_traversal",
            f"Grid traversal · {strategy}",
            "grid",
            0.93,
            ("2D indexed data", "visited state", "directional frontier"),
        )

    if "graph" in shapes and has_visited:
        return _graph_profile(identifiers, recursive)

    if re.search(r"\b(?:std::)?sort\s*\(", compact):
        return AlgorithmProfile(
            "sorting",
            "Array sorting",
            "array",
            0.88,
            ("sorting operation", "sequence state"),
        )

    # A 2D table (an equation system, a matrix power) is drawn as a grid, not as its first column;
    # memoised recursion keeps its call tree.
    if "wide_matrix" in shapes and not recursive:
        return AlgorithmProfile(
            "matrix_processing",
            "Matrix processing",
            "grid",
            0.7,
            ("2D state", "indexed matrix access"),
        )

    indexed_writes = len(re.findall(r"\b[A-Za-z_]\w*\s*\[[^\]]+\]\s*=", compact))
    if "numeric_array" in shapes and loop_count >= 2 and indexed_writes:
        return AlgorithmProfile(
            "sorting",
            "Comparison-based array algorithm",
            "array",
            0.78,
            ("nested loops", "indexed array updates"),
        )

    if recursive:
        return AlgorithmProfile(
            "recursion",
            f"Recursive algorithm · {recursive}()",
            "call_tree",
            0.88,
            ("self-recursive function call", "growing call stack"),
        )

    if "matrix" in shapes:
        return AlgorithmProfile(
            "matrix_processing",
            "Matrix processing",
            "grid",
            0.7,
            ("2D state", "indexed matrix access"),
        )

    if "numeric_array" in shapes and loop_count:
        return AlgorithmProfile(
            "array_processing",
            "Array iteration",
            "array",
            0.68,
            ("numeric sequence", "iterative processing"),
        )

    return AlgorithmProfile(
        "generic",
        "General C++ execution",
        "execution",
        0.45,
        ("No specialized pattern matched",),
    )


def _classify(features: _FeatureVisitor, shapes: set[str]) -> AlgorithmProfile:
    names = features.names
    methods = features.method_calls
    has_visited = bool(names & VISITED_LIKE_NAMES)
    has_frontier = bool(names & {"stack", "queue", "frontier", "deque"})
    has_directions = bool(names & {"dirs", "directions", "dx", "dy"})

    if (
        "grid" in shapes
        and features.max_subscript_depth >= 2
        and has_visited
        and (has_frontier or has_directions)
    ):
        strategy = "BFS" if "popleft" in methods else "DFS / stack traversal"
        return AlgorithmProfile(
            "grid_traversal",
            f"Grid traversal · {strategy}",
            "grid",
            0.96,
            ("2D indexed data", "visited matrix", "directional frontier"),
        )

    if "graph" in shapes and has_visited:
        if "popleft" in methods:
            name, kind = "Breadth-first search", "bfs"
        elif features.recursive_functions:
            name, kind = "Depth-first search · recursive", "dfs"
        else:
            name, kind = "Depth-first search · iterative", "dfs"
        return AlgorithmProfile(
            kind,
            name,
            "graph",
            0.9,
            ("adjacency structure", "visited/parent state", "traversal frontier"),
        )

    if "sort" in methods or "sorted" in features.direct_calls:
        return AlgorithmProfile(
            "sorting",
            "Array sorting",
            "array",
            0.88,
            ("sorting operation", "sequence state"),
        )

    if (
        "numeric_array" in shapes
        and features.max_loop_depth >= 2
        and features.subscript_writes
    ):
        return AlgorithmProfile(
            "sorting",
            "Comparison-based array algorithm",
            "array",
            0.76,
            ("nested loops", "indexed array updates"),
        )

    if features.recursive_functions:
        function_name = sorted(features.recursive_functions)[0]
        return AlgorithmProfile(
            "recursion",
            f"Recursive algorithm · {function_name}()",
            "call_tree",
            0.9,
            ("self-recursive function call", "growing call stack"),
        )

    if "matrix" in shapes and features.max_subscript_depth >= 2:
        return AlgorithmProfile(
            "matrix_processing",
            "Matrix processing",
            "grid",
            0.7,
            ("2D state", "indexed matrix access"),
        )

    if "numeric_array" in shapes and features.max_loop_depth:
        return AlgorithmProfile(
            "array_processing",
            "Array iteration",
            "array",
            0.66,
            ("numeric sequence", "iterative processing"),
        )

    return AlgorithmProfile(
        "generic",
        "General Python execution",
        "execution",
        0.45,
        ("No specialized pattern matched",),
    )


def _edge_id_lists(source: str) -> frozenset[str]:
    """Lists filled with edge numbers (`g[a].push_back(edges.size())`): their rows are not neighbours."""
    return frozenset(
        re.findall(r"\b([A-Za-z_]\w*)\s*\[[^\]]*\]\s*\.\s*(?:push_back|emplace_back|append)\s*\(\s*(?:len\s*\(\s*\w+\s*\)|\w+\s*\.\s*size\s*\(\s*\))\s*\)", source)
    )


def _runtime_shapes(
    scopes: list[dict[str, Any]],
    edge_id_lists: frozenset[str] = frozenset(),
    uses: dict[str, str] | None = None,
    tables: Iterable[str] = (),
) -> set[str]:
    """`tables`: names the code reads as `t[r][c]`, so a row of two is no (value, label) pair."""
    shapes: set[str] = set()
    for scope in scopes:
        for name, value in scope.items():
            # A queue or stack of (row, col) pairs is a frontier, not a table.
            if _is_grid(value) and name.lower() not in FRONTIER_NAMES:
                shapes.add("matrix")
                # Rows of two are usually (value, index) pairs, which read best as bars.
                if all(len(row) >= 3 for row in _used_rows(value)):
                    shapes.add("wide_matrix")
                if name.lower() not in {"vis", "visited", "seen", "dp"}:
                    shapes.add("grid")
            if _numeric_array_projection(value) is not None and not (name in tables and _is_grid(value)):
                shapes.add("numeric_array")
            if _is_adjacency(value, name, (uses or {}).get(name)) and name.lower() not in NOT_A_GRAPH_NAMES and name not in edge_id_lists:
                shapes.add("graph")
                # Rows of different lengths, or read as neighbours: a graph, not a numeric table.
                if isinstance(value, list) and (len({len(row) for row in value}) > 1 or (uses or {}).get(name) in {"matrix", "neighbours"}):
                    shapes.add("adjacency_list")
        if shapes >= {"matrix", "wide_matrix", "grid", "numeric_array", "graph", "adjacency_list"}:
            break
    return shapes


def _decode_scope(step: dict[str, Any], decoded: dict[int, Any] | None = None) -> dict[str, Any]:
    """Decode one step's variables.

    `decoded` caches results by object: the C++ tracer hands every step the same
    value object while a global is unchanged, so a large table is decoded once.
    """
    cache = decoded if decoded is not None else {}
    serialized = {**step.get("globals", {}), **step.get("locals", {})}
    registry: dict[int, dict[str, Any]] = {}
    for value in serialized.values():
        if id(value) not in cache:
            _index_serialized(value, registry)
    scope = {}
    for name, value in serialized.items():
        if id(value) not in cache:
            cache[id(value)] = _decode_value(value, registry, set())
        scope[name] = cache[id(value)]
    return scope


def _index_serialized(value: Any, registry: dict[int, dict[str, Any]]) -> None:
    if not isinstance(value, dict):
        return
    object_id = value.get("object_id")
    if object_id is not None and value.get("type") != "reference":
        registry[object_id] = value
    for item in value.get("items", []):
        _index_serialized(item, registry)
    for entry in value.get("entries", []):
        _index_serialized(entry.get("key"), registry)
        _index_serialized(entry.get("value"), registry)


SET_CLASSES = frozenset({"set", "multiset", "unordered_set"})


class _SetItems(list):
    """Decoded members of a set: a list for every view, but never a table of rows."""

    # `usage._changed_cells` marks new members, not positions, of an unordered container.
    unordered = True


class _Words(list):
    """Strings of different lengths (`pear`, `fig`): one cell each, never the rows of a map."""


class _ObjectFields(dict):
    """Decoded fields of an instance of a class the program defined."""


class _PartialItems(list):
    """The first entries of a list too long to read whole; `total` is its real size, if known."""

    def __init__(self, items: Iterable[Any], total: int | None) -> None:
        super().__init__(items)
        self.total = total if isinstance(total, int) and total > len(self) else None



def _decode_value(
    value: Any,
    registry: dict[int, dict[str, Any]],
    seen: set[int],
) -> Any:
    if not isinstance(value, dict):
        return None
    type_name = value.get("type")
    if type_name == "reference":
        target = registry.get(value.get("object_id"))
        return _decode_value(target, registry, seen) if target else None
    if type_name in {"none", "bool", "int", "float", "str"}:
        return value.get("value")
    if type_name == "range":
        range_value = value.get("value", {})
        return list(
            range(
                range_value.get("start", 0),
                range_value.get("stop", 0),
                range_value.get("step", 1),
            )
        )[:MAX_VISUAL_ITEMS]

    object_id = value.get("object_id")
    if object_id is not None:
        if object_id in seen:
            return None
        seen = {*seen, object_id}

    if type_name in {"list", "tuple", "set", "frozenset"}:
        items = [
            _decode_value(item, registry, seen)
            for item in value.get("items", [])[:MAX_VISUAL_ITEMS]
        ]
        unordered = type_name in {"set", "frozenset"} or value.get("class_name") in SET_CLASSES
        if unordered:
            return _SetItems(items)
        if value.get("truncated") and not value.get("fill"):
            # Only the first entries were read; the rest are unknown (not zero).
            return _PartialItems(items, value.get("length"))
        return items
    if type_name == "dict":
        # A program's own object (`Node`): its fields, never a graph's adjacency dict.
        decoded: dict[Any, Any] = _ObjectFields() if value.get("class_name") not in (None, "dict") else {}
        for entry in value.get("entries", [])[:MAX_VISUAL_ITEMS]:
            key = _decode_value(entry.get("key"), registry, seen)
            item = _decode_value(entry.get("value"), registry, seen)
            try:
                decoded[key] = item
            except TypeError:
                # `dist[(r, c)]`: a tuple is decoded as a list.
                decoded[tuple(key) if isinstance(key, list) and all(_is_single_value(part) for part in key) else str(key)] = item
        return decoded
    return None


def _visualization_for(
    profile: AlgorithmProfile,
    scope: dict[str, Any],
    step: dict[str, Any],
    extents: dict[str, tuple[int, int]] | None = None,
    line_text: str = "",
    language: str = "cpp",
) -> dict[str, Any]:
    if profile.renderer == "grid":
        return _grid_visualization(scope, step, None, extents, dict(profile.reached_rules), None, profile.cell_subscripts, profile.land, profile)
    if profile.renderer == "array":
        return _array_visualization(scope, profile, None, extents)
    if profile.renderer == "graph":
        return _graph_visualization(scope, None, neighbour_loops=profile.neighbour_loops, profile=profile)
    if profile.renderer in {"stack", "queue"}:
        return container_model(profile.renderer, profile.focus[0], scope.get(profile.focus[0]), line_text, language)
    if profile.renderer == "linked_list":
        return linked_list_model(step, line_text, language, profile.list_pointers)
    if profile.renderer == "call_tree":
        return _call_tree_visualization(step)
    return _execution_visualization(step)


def _call_tree_visualization(step: dict[str, Any]) -> dict[str, Any]:
    frames = step.get("stack", [])
    # Deep stacks keep only the outermost and innermost frames; `hidden` counts the rest.
    return {
        "renderer": "call_tree",
        "ready": bool(frames),
        "frames": frames,
        "hidden": max(0, int(step.get("depth", len(frames))) - len(frames)),
    }


def _execution_visualization(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "renderer": "execution",
        "event": step.get("event"),
        "line": step.get("line"),
        "function": step.get("function"),
    }


def _named_values(
    scope: dict[str, Any],
    name: str | None,
    preferred_names: Iterable[str],
) -> Iterable[tuple[str, Any]]:
    """Candidates for a view: the chosen variable only, or every variable by preference."""
    if name is None:
        return _preferred_values(scope, preferred_names)
    return [(name, scope[name])] if name in scope else []


def _grid_visualization(
    scope: dict[str, Any],
    step: dict[str, Any],
    name: str | None = None,
    extents: dict[str, tuple[int, int]] | None = None,
    reached_rules: dict[str, str] | None = None,
    picks: dict[str, str] | None = None,
    cell_subscripts: tuple[tuple[str, str, str], ...] = (),
    land: frozenset[str] = frozenset(),
    profile: AlgorithmProfile | None = None,
) -> dict[str, Any]:
    """`picks` (chosen before Run) names the visited table, the distance table written on
    the cells and the queue or stack in the frontier; then nothing is guessed by name.
    `cell_subscripts` (`a[rr][cc]` in the code) mark the current cell of a drawn grid.
    `land`: wall characters the search walks on (`_land_characters`), drawn as cells."""
    if name is None:
        # A character map (the maze, the board) is the grid; tables beside it only mark it. In a
        # table program the table is, not a list of words (`cmd = input().split()`).
        focus = profile.focus if profile and profile.kind == "matrix_processing" else ()
        grid_name, grid = _find_grid(scope, focus) if focus else (None, None)
        if grid is None:
            grid_name, grid = _character_map(scope)
        if grid is None and not focus:
            grid_name, grid = _find_grid(scope)
    else:
        value = scope.get(name)
        # A picked map half-way through `cin >> a[i][j]` has a short last row; draw it filling
        # cell by cell, as Auto does, not the last full-row state.
        being_read = isinstance(value, list) and all(isinstance(row, str) for row in value) and _being_read(value)
        grid_name, grid = (name, value) if _is_grid(value) or being_read else (None, None)
    if grid is None:
        return {"renderer": "grid", "ready": False}
    rows = _normalize_grid(_used_rows(grid))
    names = [grid_name]
    blocked = {number for maze, number in (profile.number_walls if profile else ()) if maze == grid_name}
    walls = _wall_cells(rows, land, blocked)
    # A character map (`a`) and a number table (`dp`) are drawn as one grid: the map
    # while the table is still all zero (the input is being read), then the table's
    # numbers with the map's walls kept in place.
    pair = _map_and_table(scope) if picks is None else _picked_table(scope, grid_name, grid, picks.get("distance"))
    if pair is not None:
        (map_name, map_rows), (table_name, table_rows) = pair
        walls = _wall_cells(map_rows, land, blocked)
        # A dict of distances has an entry only for the cells reached, the start's 0 included.
        filled = isinstance(scope.get(table_name), dict) or any(_has_content(cell) for row in table_rows for cell in row)
        height = max(len(map_rows), len(table_rows))
        width = max((len(row) for row in [*map_rows, *table_rows]), default=0)
        rows = [
            [
                # A number maze's wall (`1`) would read as a distance among the distances.
                "#" if (row, column) in walls and filled and blocked
                else _cell(map_rows, row, column, "\0")
                if (row, column) in walls or not filled
                else _cell(table_rows, row, column, 0)
                for column in range(width)
            ]
            for row in range(height)
        ]
        grid_name = table_name if filled else map_name
        names = [table_name, map_name]
    # The largest part used anywhere in the trace keeps the grid one size from start to end,
    # including while the input is still being read into it.
    used = [(extents or {}).get(variable, (0, 0)) for variable in names]
    # Cells the program does not have yet are left blank, and `size` says how much it has.
    size = [len(rows), max((len(row) for row in rows), default=0)]
    target_height = max([size[0], *(height for height, _ in used)])
    target_width = max([size[1], *(width for _, width in used)])
    rows = [
        list(row) + ["\0"] * (target_width - len(row))
        for row in rows + [[] for _ in range(target_height - len(rows))]
    ]
    full_height = len(rows)
    full_width = max((len(row) for row in rows), default=0)
    row_count = _visible_extent(
        full_height,
        [index for index, row in enumerate(rows) if any(_has_content(cell) for cell in row)]
        + [height - 1 for height, _ in used if height],
        scope.get("n"),
        MAX_VISUAL_ROWS,
    )
    column_count = _visible_extent(
        full_width,
        [index for row in rows for index, cell in enumerate(row) if _has_content(cell)]
        + [width - 1 for _, width in used if width],
        scope.get("m", scope.get("n")),
        MAX_VISUAL_COLUMNS,
    )
    if not row_count or not column_count:
        return {"renderer": "grid", "ready": False}
    rows = [row[:column_count] for row in rows[:row_count]]

    if picks is None:
        visited_name, visited = _find_visited(scope, row_count, column_count, reached_rules)
    else:
        visited_name = picks.get("visited") or None
        visited = _cell_marks(scope.get(visited_name), row_count, column_count) or (
            _reached_marks(scope.get(visited_name), row_count, column_count, (reached_rules or {}).get(visited_name)) if visited_name else None
        )
        visited = visited or [[False] * column_count for _ in range(row_count)]
    # A wall is never visited, whatever value a table keeps for it.
    for row, column in walls:
        if row < row_count and column < column_count:
            visited[row][column] = False
    # `vis[nx][ny]` marks the cell as much as `a[nx][ny]`: the visited table is drawn on it.
    drawn = {*names, visited_name}
    frontier_name, frontier = _frontier_cells(scope, row_count, column_count, None if picks is None else picks.get("frontier", ""))
    # So does the cell taken out of the queue, `r, c = q.popleft()`.
    popped = [(row, column) for queue_name, row, column in (profile.popped_cells if profile else ()) if queue_name == frontier_name]
    indexed = [*popped, *((row, column) for grid, row, column in cell_subscripts if grid in drawn)]
    code_roles = {
        (row, column): "current" if (row, column) in popped else "candidate"
        for row, column in indexed if (row, column) in popped or (profile and {row, column} <= profile.neighbour_cells)
    }
    active, active_names, coordinates, pairs = _active_cells(scope, row_count, column_count, indexed, guess=picks is None, code_roles=code_roles)
    queue = scope.get(frontier_name) if frontier_name else None
    current_row, row_name = _current_row(step, profile, grid_name)
    return {
        "renderer": "grid",
        "ready": True,
        "name": grid_name,
        # The queue only boxes cells; its order is in Variables (the user's choice 2026-11-19).
        "uses": _unique_names([*names, visited_name, *active_names, row_name]),
        "rows": rows,
        **({"current_row": current_row} if current_row is not None else {}),
        "walls": [
            {"row": row, "column": column}
            for row, column in sorted(walls)
            if row < row_count and column < column_count
        ],
        "visited": visited,
        "active": active,
        "frontier": frontier,
        # Coordinates as numbers and the queue in its order: the coloured cells alone show
        # neither which variable holds a cell nor which cell leaves the queue next.
        "coordinates": coordinates,
        "pairs": pairs,
        "queue": (
            {"name": frontier_name, "entries": [f"({item[0]}, {item[1]})" for item in queue[:MAX_VISUAL_ITEMS]]}
            if isinstance(queue, list)
            else None
        ),
        "truncated": full_height > MAX_VISUAL_ROWS or full_width > MAX_VISUAL_COLUMNS,
        **({"size": size} if size[0] < row_count or size[1] < column_count else {}),
        "event": step.get("event"),
    }


def _current_row(step: dict[str, Any], profile: AlgorithmProfile | None, grid_name: str | None) -> tuple[int | None, str | None]:
    """Which row of the drawn table `for row in m` is at, and the variable holding it: found by
    the row itself, since two rows can hold the same numbers."""
    variables = {**step.get("globals", {}), **step.get("locals", {})}
    held = [row.get("object_id") for row in (variables.get(grid_name) or {}).get("items", [])]
    for table, name, first, last in profile.row_loops if profile else ():
        row = (variables.get(name) or {}).get("object_id")
        if table == grid_name and first <= (step.get("line") or 0) <= last and row is not None and row in held:
            return held.index(row), name
    return None, None


WALL_CHARACTERS = frozenset("#*")


def _grid_extents(scopes: list[dict[str, Any]]) -> dict[str, tuple[int, int]]:
    """Rows and columns holding data in each 2D array (and the used length of each 1D
    array, as `(length, 0)`) over the whole trace."""
    extents: dict[str, tuple[int, int]] = {}
    measured: dict[int, tuple[int, int]] = {}
    for scope in scopes:
        for name, value in scope.items():
            if not isinstance(value, list) or not value:
                continue
            if not all(isinstance(row, (list, str)) for row in value):
                if id(value) not in measured:
                    used = max((index for index, item in enumerate(value) if _has_content(item)), default=-1) + 1
                    measured[id(value)] = (used, 0)
                previous = extents.get(name, (0, 0))
                extents[name] = (max(previous[0], measured[id(value)][0]), 0)
                continue
            if id(value) not in measured:
                rows = _normalize_grid(_used_rows(value))
                content = [
                    (row_index, column_index)
                    for row_index, row in enumerate(rows)
                    for column_index, cell in enumerate(row)
                    if _has_content(cell)
                ]
                measured[id(value)] = (
                    max((row for row, _ in content), default=-1) + 1,
                    max((column for _, column in content), default=-1) + 1,
                )
            height, width = measured[id(value)]
            previous = extents.get(name, (0, 0))
            extents[name] = (max(previous[0], height), max(previous[1], width))
    return extents


def _shown_lengths(
    steps: list[dict[str, Any]],
    scopes: list[dict[str, Any]],
    source_lines: list[str],
    language: str,
    loops: list[Any],
) -> dict[str, int]:
    """How much of each 1D list is the program's data even where it holds 0: all of a Python list
    read whole, and up to the last entry some line writes (`cin >> a[i]`, i = n) otherwise."""
    lengths: dict[str, int] = {}
    one_line = {loop.first_line for loop in loops if loop.first_line == loop.last_line} if language == "cpp" else set()
    lines = [step.get("line") for step in steps]
    for index, (step, scope) in enumerate(zip(steps, scopes)):
        if language == "python":
            for name, value in scope.items():
                if isinstance(value, list) and len(value) < MAX_ITEMS:
                    lengths[name] = max(lengths.get(name, 0), len(value))
        # A one-line C++ loop also stops before it starts and once it has ended, where `i` may be
        # past the last entry: only a stop between two others of the same line is in its body.
        if lines[index] in one_line and lines[index - 1 : index + 2] != [lines[index]] * 3:
            continue
        for name, _, node, write, table in _line_subscripts(_line_text(step, source_lines, language), language):
            values, position = scope.get(name), _index_value(node, scope, language)
            if write and not table and isinstance(values, list) and position is not None and 0 <= position < len(values):
                if not isinstance(values[position], (list, str)):
                    lengths[name] = max(lengths.get(name, 0), position + 1)
    return lengths


def _line_text(step: dict[str, Any], source_lines: list[str], language: str) -> str:
    line = step.get("line")
    text = source_lines[line - 1] if isinstance(line, int) and 1 <= line <= len(source_lines) else ""
    return re.sub(r"//.*$", "", text) if language == "cpp" else text.split("#", 1)[0]


_LINE_NAMES: dict[str, tuple[str, ...]] = {}


def _character_map(scope: dict[str, Any]) -> tuple[str | None, list[Any] | None]:
    """The first character grid that is not a search's bookkeeping (`mov`, `vis`)."""
    skip = {"vis", "visited", "seen", *REACHED_GRID_NAMES}
    for name, value in _preferred_values(scope, ("grid", "board", "maze", "matrix", "map", "mp", "a", "s", "g")):
        if name.lower() in skip or not isinstance(value, list) or not value or isinstance(value, _Words):
            continue
        if not all(isinstance(row, str) for row in value):
            # `[["-"] * 3 for _ in range(3)]`: a board of single characters.
            if name.lower() not in FRONTIER_NAMES and _is_char_grid(value) and all(len(cell) <= 1 for row in value for cell in row):
                return name, value
            continue
        if len(value) > 1 and all(len(row) == 1 for row in value):
            continue  # `row = ["X", "-", "-"]`: one row of a board, not a map one column wide
        # Before the input is read a C++ char grid is all empty rows, and while it is read its
        # last row is still short (`["########", "#"]`); it is still the map (CSES Labyrinth
        # drew the all-zero `back` table instead).
        if _is_grid(value) or all(row == "" for row in value) or _being_read(value):
            return name, value
    return None, None


def _being_read(rows: list[str]) -> bool:
    """Rows of one width except a shorter, non-empty last one: a map half-way through input."""
    used = _used_rows(rows)
    if not used or not used[-1]:
        return False
    widths = {len(row) for row in used[:-1]}
    return len(widths) <= 1 and len(used[-1]) <= min(widths, default=len(used[-1]))


def _map_and_table(
    scope: dict[str, Any],
) -> tuple[tuple[str, list[list[Any]]], tuple[str, list[list[Any]]]] | None:
    """A character grid plus a numeric grid, as in grid DP (`a` and `dp`)."""
    character_grid = number_grid = None
    for name, value in _preferred_values(scope, ("grid", "board", "maze", "matrix", "a", "dp")):
        if name.lower() in {"vis", "visited", "seen"}:
            continue
        # A C++ char grid before any input is read: every row is still an empty string.
        if (
            character_grid is None
            and isinstance(value, list)
            and value
            and all(row == "" for row in value)
        ):
            character_grid = (name, [])
            continue
        if not _is_grid(value):
            continue
        rows = _normalize_grid(_used_rows(value))
        cells = [cell for row in rows for cell in row]
        if character_grid is None and all(isinstance(cell, str) and len(cell) <= 1 for cell in cells):
            character_grid = (name, rows)
        elif number_grid is None and all(_is_number(cell) for cell in cells):
            number_grid = (name, rows)
    if character_grid is None or number_grid is None:
        return None
    # The table must cover the map, which rules out small tables such as `dirs`.
    map_rows, table_rows = character_grid[1], number_grid[1]
    if len(table_rows) < len(map_rows) or max(map(len, table_rows), default=0) < max(map(len, map_rows), default=0):
        return None
    return character_grid, number_grid


def _wall_cells(rows: list[list[Any]], land: frozenset[str] = frozenset(), blocked: Iterable[int] = ()) -> set[tuple[int, int]]:
    return {
        (row_index, column_index)
        for row_index, row in enumerate(rows)
        for column_index, cell in enumerate(row)
        if (isinstance(cell, str) and cell in WALL_CHARACTERS and cell not in land) or (_is_index(cell) and cell in blocked)
    }


def _land_characters(
    scopes: list[dict[str, Any]],
    visited_names: tuple[str, ...],
    rules: dict[str, str],
) -> frozenset[str]:
    """Wall characters (`#`) a visited table marks on a character map somewhere in the trace:
    the land a search walks on (counting islands of `#`), so drawn as cells, not walls."""
    land: set[str] = set()
    measured: set[tuple[int, int]] = set()
    for scope in scopes:
        tables = [(name, scope[name]) for name in visited_names if _is_grid(scope.get(name)) or _coordinates(scope.get(name))]
        if not tables:
            continue
        for grid in scope.values():
            if not isinstance(grid, list) or not grid or not all(isinstance(row, str) for row in grid):
                continue
            rows = _normalize_grid(_used_rows(grid))
            width = max((len(row) for row in rows), default=0)
            for name, table in tables:
                if (id(grid), id(table)) in measured:
                    continue
                measured.add((id(grid), id(table)))
                marks = _cell_marks(table, len(rows), width) or _reached_marks(table, len(rows), width, rules.get(name)) or []
                land.update(
                    cell
                    for row, mark_row in zip(rows, marks)
                    for cell, mark in zip(row, mark_row)
                    if mark and cell in WALL_CHARACTERS
                )
    return frozenset(land)


def _cell(rows: list[list[Any]], row: int, column: int, blank: Any) -> Any:
    if row < len(rows) and column < len(rows[row]):
        return rows[row][column]
    return blank


def _has_content(cell: Any) -> bool:
    if isinstance(cell, list):
        return any(_has_content(item) for item in cell)
    return cell not in (0, "", "\0", None) and cell is not False


def _visible_extent(size: int, content: list[int], count: Any, cap: int) -> int:
    """How much of a grid dimension to draw.

    A dimension that reaches the visual cap is a fixed-size C++ array (`dp[1005][1005]`);
    it is cut to the cells that hold data, and at least to `n` once `n` is read.
    Smaller grids are the program's own size and are drawn whole.
    """
    if size < cap:
        return size
    used = max(content) + 1 if content else 0
    if _is_index(count) and 0 < count <= size:
        used = max(used, count)
    return min(size, used)


LOWER_BOUND_NAMES = ("lo", "low", "left", "l")
UPPER_BOUND_NAMES = ("hi", "high", "right", "r")

ARRAY_NAMES = ("arr", "a", "nums", "values", "inf", "data")


def _array_visualization(
    scope: dict[str, Any],
    profile: AlgorithmProfile,
    name: str | None = None,
    extents: dict[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    preferred = (*profile.focus, *ARRAY_NAMES)
    candidates = _named_values(scope, name, preferred)
    if name is None and profile.focus:
        # Before the written array exists (input being read), draw nothing rather than the input.
        candidates = [(array_name, value) for array_name, value in candidates if array_name in profile.focus]
    for array_name, value in candidates:
        if isinstance(value, list) and not value and not isinstance(value, _SetItems):
            # In scope and empty (`q` after its last pop): drawn empty, never as the last
            # non-empty state, which is only for a variable that left scope.
            return _empty_sequence("array", array_name)
        if name is None and _is_grid(value) and any(grid == array_name for grid, _, _ in profile.cell_subscripts):
            continue  # `t[r][c]`: a table, whatever its width
        projection = _numeric_array_projection(value)
        if projection is None and array_name in profile.focus and _is_bool_list(value):
            # `can[s] = True`: a reachability table, drawn as 0/1 bars.
            projection = [int(item) for item in value], None
        if projection is None:
            continue
        numeric_values, item_labels = projection
        partial = isinstance(value, _PartialItems)
        # A partly read list is not cut at its last nonzero entry: what follows is unknown.
        length = len(numeric_values) if partial else _logical_length(scope, numeric_values, (extents or {}).get(array_name, (0, 0))[0])
        values = numeric_values[:length][:MAX_VISUAL_ITEMS]
        visualization: dict[str, Any] = {
            "renderer": "array",
            "ready": True,
            "name": array_name,
            "values": values,
            **({"labels": item_labels[: len(values)]} if item_labels is not None else {}),
            "truncated": partial or length > len(values),
        }
        _mark_partial(visualization, value)
        _annotate_indexes(visualization, scope, profile, array_name)
        return visualization
    return {"renderer": "array", "ready": False}


def _empty_sequence(renderer: str, name: str) -> dict[str, Any]:
    return {"renderer": renderer, "ready": True, "name": name, "values": [], "truncated": False, "markers": [], "uses": [name]}


def _mark_partial(visualization: dict[str, Any], value: Any) -> None:
    """Record the real size of a list only partly read (`a` has 80 entries, 50 were read)."""
    if isinstance(value, _PartialItems) and value.total is not None:
        visualization["length"] = value.total


def _cells_visualization(
    scope: dict[str, Any],
    profile: AlgorithmProfile,
    name: str,
    language: str,
    extents: dict[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """A row of cells (Array1D): like the bar view, but for values of any type."""
    value = scope.get(name)
    text = isinstance(value, str)
    if text:
        # A string picked for Array simulation: one bare character per cell.
        value = list(value)
    if isinstance(value, list) and not value:
        return _empty_sequence("cells", name)
    elif isinstance(value, list):
        partial = isinstance(value, _PartialItems)
        length = len(value) if partial else _logical_length(scope, value, (extents or {}).get(name, (0, 0))[0])
        items = value[:length][:MAX_VISUAL_ITEMS]
    else:
        return {"renderer": "cells", "ready": False}
    visualization: dict[str, Any] = {
        "renderer": "cells",
        "ready": True,
        "name": name,
        "values": items if text else [_display_value(item, language) for item in items],
        "truncated": isinstance(value, _PartialItems) or length > len(items),
    }
    _mark_partial(visualization, value)
    _annotate_indexes(visualization, scope, profile, name)
    return visualization


def _logical_length(scope: dict[str, Any], values: list[Any], extent: int = 0) -> int:
    """How much of an array to draw.

    Fixed-size C++ arrays (`dp[1000005]`, read up to the item limit) are cut to the part
    used anywhere in the trace (`extent`), so the view keeps one size, and at least to `n`.
    Entries past `n` that hold data, or a 0 the program wrote, stay visible (`dp[n]`, 1-indexed `p[n]`).
    """
    count = scope.get("n")
    has_count = _is_index(count) and 0 < count <= len(values)
    capped = len(values) >= MAX_ITEMS and extent > 0
    if not has_count and not capped:
        return len(values)
    floor = max(count if has_count else 0, extent)
    used = len(values)
    while used > floor and not values[used - 1]:
        used -= 1
    return used


def _annotate_indexes(
    visualization: dict[str, Any],
    scope: dict[str, Any],
    profile: AlgorithmProfile,
    name: str,
) -> None:
    """Name the entries index variables point at (`markers`) and fill `uses`. Which entries the
    line reads is `reading` (`_mark_line_reads`)."""
    length = len(visualization["values"])
    roles = [
        ("mid", "compare"),
        ("i", "compare"),
        ("j", "compare"),
        *((bound, "bound") for bound in LOWER_BOUND_NAMES + UPPER_BOUND_NAMES),
        ("idx", "compare"),
        ("k", "compare"),
    ]
    markers = []
    # Indexes into the part of a long list that was not read: named, so the view can say so.
    beyond = []
    indexes = {variable for _, variable in profile.subscripts}
    for variable, role in roles:
        label, index = _scope_lookup(scope, variable)
        # Only the containers a variable indexes: bubble sort's `i` counts rounds, `a` is read at
        # `a[j]`. A bound (`lo`, `hi`) that indexes nothing still marks the ends of a search.
        if (name, label) not in profile.subscripts and (role != "bound" or label in indexes):
            continue
        if _is_index(index) and 0 <= index < length:
            markers.append({"index": index, "role": role, "label": label})
        elif _is_index(index) and length <= index < visualization.get("length", length):
            beyond.append({"index": index, "label": label})
    visualization["markers"] = markers
    if beyond:
        visualization["beyond"] = beyond

    uses = [name, *(marker["label"] for marker in markers), *(entry["label"] for entry in beyond)]
    visualization["uses"] = _unique_names(uses)


def _display_value(value: Any, language: str, depth: int = 0) -> str:
    if value is None:
        return "None" if language == "python" else "?"
    if isinstance(value, bool):
        if language == "python":
            return "True" if value else "False"
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, str):
        if language == "python":
            return repr(value)
        return f"'{value}'" if len(value) == 1 else f'"{value}"'
    if isinstance(value, list):
        if depth:
            return "[…]"
        shown = ", ".join(_display_value(item, language, depth + 1) for item in value[:4])
        return f"[{shown}{', …' if len(value) > 4 else ''}]"
    if isinstance(value, dict):
        return "{…}"
    return str(value)



def _unique_names(names: Iterable[str | None]) -> list[str]:
    """Variable names a visualization draws, so the Variables panel can skip them."""
    return list(dict.fromkeys(name for name in names if name))


def _scope_lookup(scope: dict[str, Any], name: str) -> tuple[str, Any]:
    if name in scope:
        return name, scope[name]
    for key, value in scope.items():
        if key.lower() == name:
            return key, value
    return name, None


def _is_index(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _graph_visualization(
    scope: dict[str, Any],
    graph_name: str | None = None,
    label_name: str | None = None,
    picks: dict[str, str] | None = None,
    reached_rules: dict[str, str] | None = None,
    neighbour_loops: tuple[tuple[str, str], ...] = (),
    profile: AlgorithmProfile | None = None,
) -> dict[str, Any]:
    uses = dict(profile.table_uses) if profile else {}
    membership = profile.membership if profile else frozenset()
    for name, value in _named_values(scope, graph_name, ("graph", "g", "adj", "adjacency")):
        use = uses.get(_last_part(name))
        if not _is_adjacency(value, name, use) or (graph_name is None and name.lower() in NOT_A_GRAPH_NAMES):
            continue
        adjacency = _adjacency_rows(value, use) or []
        if isinstance(value, dict):
            node_values = {source for source, _ in adjacency}
        else:
            node_values = {source for source, targets in adjacency if targets}
            # Fixed-size C++ adjacency arrays have many unused rows; only keep
            # isolated vertices inside the logical 0..n-1 or 1..n range. A list of exactly n
            # rows is 0-indexed (`adj = [[1], [0], [], []]` has vertices 0..3).
            count = scope.get("n") if profile is None or profile.vertex_count is None else profile.vertex_count
            if _is_index(count) and 0 < count <= len(value):
                first = 0 if count == len(value) or adjacency[0][1] or any(0 in targets for _, targets in adjacency) else 1
                node_values.update(range(first, first + count))
            elif profile is not None and profile.vertex_count is not None and not isinstance(value, _PartialItems):
                # A Python list has a row per vertex; row 0 of a 1-indexed one belongs to none.
                numbered_from_1 = not value[0] and not any(0 in targets for _, targets in adjacency)
                node_values.update(range(int(numbered_from_1), len(value)))
        edges: list[dict[str, str]] = []
        for source, targets in adjacency:
            for target in targets:
                node_values.add(target)
                edges.append({"source": str(source), "target": str(target)})
        visited_name, visited_value = next(
            (
                (key, scope[key])
                for key in ("visited", "vis", "seen", "par", "parent")
                if key in scope
            ),
            (None, []),
        )
        numeric_nodes = [node for node in node_values if _is_index(node)]
        if visited_name in membership:
            visited = _picked_vertices(visited_value, None, True)
        elif isinstance(visited_value, list) and visited_name in {"par", "parent"}:
            visited = [
                str(index)
                for index, item in enumerate(visited_value)
                if item not in (0, False)
            ]
        elif isinstance(visited_value, list) and _is_flag_array(visited_value, numeric_nodes):
            visited = [str(index) for index, item in enumerate(visited_value) if item]
        elif isinstance(visited_value, list):
            visited = [_vertex_id(item) or str(item) for item in visited_value]
        else:
            visited = _picked_vertices(visited_value)
        if picks is not None:
            # Chosen before Run: that array (any name), or no ticks at all.
            visited_name = picks.get("visited") or None
            visited_value = scope.get(visited_name) if visited_name else []
            visited = _picked_vertices(visited_value, (reached_rules or {}).get(visited_name), _last_part(visited_name or "") in membership)
        elif visited_name is None:
            visited_name, visited = _reached_vertices(scope, numeric_nodes)
            visited_value = scope.get(visited_name) if visited_name else []
        node_ids = {str(node) for node in node_values}
        # A visited array covering vertices the graph does not draw stays in Variables.
        if isinstance(visited_value, (dict, _SetItems)) or _last_part(visited_name or "") in membership:
            covered = node_ids.issuperset(visited)
        else:
            covered = isinstance(visited_value, list) and _covers(visited_value, node_values)
        current_name = next(
            (
                key
                for key in ("u", "node", "current", "vertex", "now", "cur")
                if isinstance(scope.get(key), float) or _vertex_id(scope.get(key)) is not None
            ),
            None,
        )
        if picks is not None:
            # Chosen before Run: only that variable marks a vertex (「不用」 marks none).
            picked_name = picks.get("current")
            current_name = picked_name if picked_name and _vertex_id(scope.get(picked_name)) in node_ids else None
        elif current_name is None:
            # Whatever its name, the vertex whose neighbours the code loops over (`v[x]` → x).
            current_name = next(
                (
                    vertex
                    for graph, vertex in neighbour_loops
                    if graph == name and _vertex_id(scope.get(vertex)) in node_ids
                ),
                None,
            )
        current = None if current_name is None else _vertex_id(scope[current_name]) or str(scope[current_name])
        checking = _checking_edge(scope, edges, current_name)
        if picks is None and checking is not None and current_name is None:
            current_name, current = checking["from_name"], checking["source"]
        frontier_name, frontier = _graph_frontier(
            scope, node_ids, GRAPH_FRONTIER_NAMES if picks is None else tuple(filter(None, [picks.get("frontier")]))
        )
        if label_name is not None:
            # Picked before Run (BFS distance): that array, even when it also marks visits.
            label_name, labels = _graph_labels(scope, node_values, {name}, (label_name,))
        else:
            label_name, labels = _graph_labels(scope, node_values, {name} if visited_name in GRAPH_LABEL_NAMES else {name, visited_name})
        parents = _tree_parents(node_values, edges)
        route_name, route = _graph_route(scope, node_ids, edges, current)
        return {
            "renderer": "graph",
            "ready": True,
            "name": name,
            "uses": _unique_names([
                name,
                visited_name if covered else None,
                current_name,
                checking["to_name"] if checking else None,
                frontier_name,
                route_name,
            ]),
            # The edge from the current vertex to the neighbour it is looking at.
            "checking": {key: checking[key] for key in ("source", "target")} if checking else None,
            "nodes": sorted((str(node) for node in node_values), key=_vertex_order),
            "edges": edges[:100],
            "visited": visited,
            "current": current,
            "frontier": (
                {"name": frontier_name, "items": frontier}
                if frontier_name
                else None
            ),
            "labels": {"name": label_name, "values": labels} if label_name else None,
            # The path a backtracking loop has built so far (`route`), in order.
            "route": route,
            # A tree is laid out from its root down instead of around a circle.
            "layout": "tree" if parents else None,
            "parents": parents,
        }
    return {"renderer": "graph", "ready": False}


ROUTE_NAMES = ("route", "path", "ans", "answer", "res", "result", "trace", "way", "walk", "order")


def _graph_route(
    scope: dict[str, Any],
    node_ids: set[str],
    edges: list[dict[str, str]],
    current: str | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """A list of vertices the code builds as an answer path (CSES 1667 walks back from n by
    `dis`, pushing each vertex): drawn as a highlighted path. While it is being built, the
    vertex the walk has moved to (`now`) continues the path when an edge joins them."""
    joined = {(edge["source"], edge["target"]) for edge in edges}
    for name in ROUTE_NAMES:
        key, value = _scope_lookup(scope, name)
        if not isinstance(value, list) or not value:
            continue
        items = [str(item) for item in value if _is_index(item)]
        if len(items) != len(value) or not all(item in node_ids for item in items):
            continue
        last = items[-1]
        extends = current is not None and current != last and ((last, current) in joined or (current, last) in joined)
        return key, {"name": key, "items": items, **({"next": current} if extends else {})}
    return None, None


def _vertex_id(value: Any) -> str | None:
    """A vertex as the drawing names it (`3`, `A`, `(0, 1)`), None for a value that is no vertex."""
    if isinstance(value, list):
        value = tuple(value)
    return str(value) if isinstance(value, (int, str, tuple)) and not isinstance(value, bool) else None


def _vertex_order(node: str) -> tuple[bool, int, str]:
    """Numbers by value (2 before 10), then names."""
    return (not node.isdigit(), int(node) if node.isdigit() else 0, node)


def _covers(flags: list[Any], node_values: set[Any]) -> bool:
    """Every set entry of a per-vertex array belongs to a drawn vertex."""
    drawn = {str(node) for node in node_values}
    return all(str(index) in drawn for index, flag in enumerate(flags) if flag not in (0, False, None, -1))


REACHED_VERTEX_NAMES = ("team", "color", "colour", "side", "dist", "dis", "depth", "level", "comp")


def _reached_vertices(scope: dict[str, Any], numeric_nodes: list[int]) -> tuple[str | None, list[str]]:
    """Vertices a search has reached, read from a per-vertex state array: anything but
    0/-1/false, and not an 'infinity' placeholder."""
    for name in REACHED_VERTEX_NAMES:
        key, value = _scope_lookup(scope, name)
        if isinstance(value, dict) and not isinstance(value, _ObjectFields) and value:
            return key, _picked_vertices(value, None, True)
        if not isinstance(value, list) or not numeric_nodes:
            continue
        reached = [
            str(node)
            for node in numeric_nodes
            if 0 <= node < len(value)
            and _is_number(value[node])
            and value[node] not in (0, -1)
            and abs(value[node]) < 10**9
        ]
        return key, reached
    return None, []


def _tree_parents(node_values: set[Any], edges: list[dict[str, str]]) -> dict[str, str] | None:
    """Parent of every vertex when the graph is a tree rooted at its smallest vertex."""
    nodes = sorted(str(node) for node in node_values)
    pairs = {tuple(sorted((edge["source"], edge["target"]))) for edge in edges if edge["source"] != edge["target"]}
    if len(nodes) < 2 or len(pairs) != len(nodes) - 1:
        return None
    neighbours: dict[str, list[str]] = {node: [] for node in nodes}
    for first, second in pairs:
        if first not in neighbours or second not in neighbours:
            return None
        neighbours[first].append(second)
        neighbours[second].append(first)
    root = min(nodes, key=_vertex_order)
    parents: dict[str, str] = {}
    seen = {root}
    queue = [root]
    for node in queue:
        for child in sorted(neighbours[node], key=lambda value: (len(value), value)):
            if child not in seen:
                seen.add(child)
                parents[child] = node
                queue.append(child)
    return parents if len(seen) == len(nodes) else None


CURRENT_VERTEX_NAMES = ("u", "node", "current", "vertex", "cur", "now", "x", "s", "from")
NEIGHBOUR_NAMES = ("v", "next", "nxt", "to", "nb", "neighbor", "neighbour", "child", "y", "w", "nx", "prev", "pre", "p")


def _checking_edge(
    scope: dict[str, Any],
    edges: list[dict[str, str]],
    current_name: str | None,
) -> dict[str, str] | None:
    """The edge a traversal is looking at: the current vertex and a neighbour variable
    that an edge of the graph really joins (two unrelated integers never qualify)."""
    joined = {(edge["source"], edge["target"]) for edge in edges}
    sources = [current_name] if current_name else list(CURRENT_VERTEX_NAMES)
    for source_name in sources:
        source = _vertex_id(scope.get(source_name))
        if source is None:
            continue
        for target_name in NEIGHBOUR_NAMES:
            target = _vertex_id(scope.get(target_name))
            if target_name == source_name or target is None:
                continue
            if (source, target) in joined or (target, source) in joined:
                return {"from_name": source_name, "to_name": target_name, "source": source, "target": target}
    return None



GRAPH_FRONTIER_NAMES = ("q", "queue", "que", "frontier", "st", "stack", "pq")
# Per-node arrays worth printing beside each vertex, most useful first.
GRAPH_LABEL_NAMES = (
    "dis", "dist", "distance", "d", "depth", "level", "color", "colour", "team",
    "comp", "component", "sub", "subtree", "sz", "size", "cnt",
    "par", "parent", "p", "prev", "pre", "from",
)


def _graph_frontier(
    scope: dict[str, Any],
    node_ids: set[str],
    names: Iterable[str] = GRAPH_FRONTIER_NAMES,
) -> tuple[str | None, list[str]]:
    """The BFS queue or DFS stack: a list whose entries are all vertices of the graph."""
    for name in names:
        key, value = _scope_lookup(scope, name)
        if not isinstance(value, list):
            continue
        if all(_vertex_id(item) in node_ids for item in value):
            return key, [_vertex_id(item) for item in value[:MAX_VISUAL_ITEMS]]
    return None, []


def _graph_labels(
    scope: dict[str, Any],
    node_values: set[Any],
    taken: set[str | None],
    names: Iterable[str] = GRAPH_LABEL_NAMES,
) -> tuple[str | None, dict[str, Any]]:
    """Values of a per-vertex array or dict such as `dis[v]`, keyed by vertex."""
    numeric_nodes = [node for node in node_values if _is_index(node)]
    for name in names:
        key, value = _scope_lookup(scope, name)
        if key in taken or not isinstance(value, (list, dict)) or isinstance(value, _ObjectFields):
            continue
        if isinstance(value, dict):
            labels = {str(node): value[node] for node in node_values if _is_single_value(value.get(node))}
            if labels:
                return key, labels
            continue
        if not all(isinstance(item, (int, float, str)) for item in value):
            continue
        # Fixed-size C++ arrays only carry their first entries; skip vertices past them.
        labels = {str(node): value[node] for node in numeric_nodes if 0 <= node < len(value)}
        if labels:
            return key, labels
    return None, {}



def _find_grid(scope: dict[str, Any], focus: tuple[str, ...] = ()) -> tuple[str | None, list[Any] | None]:
    """`focus`: the tables the loops write, first one first; then no other is drawn before them."""
    candidates = [(name, scope[name]) for name in focus if name in scope] if focus else _preferred_values(
        scope,
        ("grid", "board", "maze", "matrix", "dp", "a"),
    )
    for name, value in candidates:
        # A queue of (row, col) pairs is the frontier drawn on a grid, not the grid itself.
        if (_is_grid(value) or (focus and _is_ragged(value))) and name.lower() not in {"vis", "visited", "seen"} | FRONTIER_NAMES:
            return name, value
    return None, None


def _find_visited(
    scope: dict[str, Any],
    rows: int,
    columns: int,
    reached_rules: dict[str, str] | None = None,
) -> tuple[str | None, list[list[bool]]]:
    for name in ("vis", "visited", "seen"):
        value = scope.get(name)
        marks = _cell_marks(value, rows, columns)
        if marks:
            return name, marks
        if not isinstance(value, list) or len(value) < rows:
            continue
        if all(isinstance(row, list) and len(row) >= columns for row in value[:rows]):
            return name, [
                [bool(cell) for cell in row[:columns]]
                for row in value[:rows]
            ]
    for name in REACHED_GRID_NAMES:
        key, value = _scope_lookup(scope, name)
        if isinstance(value, dict):
            marks = _cell_marks(value, rows, columns)
        else:
            marks = _reached_marks(value, rows, columns, (reached_rules or {}).get(key), bools=False)
        if marks and any(any(row) for row in marks):
            return key, marks
    return None, [[False] * columns for _ in range(rows)]


def _coordinates(value: Any) -> list[tuple[int, int]]:
    """The (row, column) pairs a set, list or dict of cells holds (`seen = {(0, 0)}`), [] when it
    holds anything else. `seen[(r, c)] = False` is a cell not reached."""
    if not isinstance(value, (list, dict)) or isinstance(value, _ObjectFields):
        return []
    items = [cell for cell, mark in value.items() if mark is not False] if isinstance(value, dict) else value
    pairs = all(isinstance(item, (list, tuple)) and len(item) == 2 and all(_is_index(part) for part in item) for item in items)
    return [(item[0], item[1]) for item in items] if pairs else []


def _cell_marks(value: Any, rows: int, columns: int) -> list[list[bool]] | None:
    """The cells a collection of coordinates marks, None when `value` is none."""
    cells = set(_coordinates(value))
    # shortcut: on a map two columns wide, a list of pairs is read as a table with a row per row.
    if not cells or (isinstance(value, list) and not isinstance(value, _SetItems) and columns <= 2):
        return None
    return [[(row, column) in cells for column in range(columns)] for row in range(rows)]


def _reached_marks(
    value: Any,
    rows: int,
    columns: int,
    rule: str | None = None,
    bools: bool = True,
) -> list[list[bool]] | None:
    """Which cells a table marks as reached (`_reached_test`; with `bools`, the True cells of a
    bool table too)."""
    rows_of = _normalize_grid(_used_rows(value)) if isinstance(value, list) else []
    cells = [cell for row in rows_of for cell in row]
    if bools and cells and all(isinstance(cell, bool) for cell in cells):
        reached = lambda cell: cell is True  # noqa: E731
    else:
        reached = _reached_test(cells, rule)
    if reached is None:
        return None
    return [
        [reached(rows_of[row][column]) if row < len(rows_of) and column < len(rows_of[row]) else False
         for column in range(columns)]
        for row in range(rows)
    ]


def _picked_vertices(value: Any, rule: str | None = None, by_key: bool = False) -> list[str]:
    """Vertices a picked visited array marks: a flag or distance per vertex (`vis[v]`,
    `dist[v] = -1` until reached), or a set / list of the vertices themselves. `by_key`: the code
    asks `v in seen`, so a list holds the vertices and a dict has them as keys; otherwise a dict
    marks the keys with a flag or distance set."""
    if isinstance(value, dict) and not isinstance(value, _ObjectFields):
        held = list(value.values())
        numeric = _reached_test(held, rule) if not by_key and all(_is_number(mark) for mark in held) else None
        return [
            _vertex_id(vertex) or str(vertex)
            for vertex, mark in value.items()
            if (numeric(mark) if numeric else mark is not False and (by_key or mark is not None))
        ]
    if not isinstance(value, list) or not value:
        return []
    if not by_key and all(isinstance(item, bool) for item in value):
        return [str(index) for index, item in enumerate(value) if item]
    if by_key or isinstance(value, _SetItems) or not all(_is_number(item) for item in value):
        return [vertex for item in value if (vertex := _vertex_id(item)) is not None]
    reached = _reached_test(value, rule)
    return [str(index) for index, item in enumerate(value) if reached and reached(item)]


def _picked_table(
    scope: dict[str, Any],
    map_name: str | None,
    map_value: Any,
    table_name: str | None,
) -> tuple[tuple[str, list[list[Any]]], tuple[str, list[list[Any]]]] | None:
    """The map and the distance table picked before Run, drawn as one grid like `_map_and_table`."""
    table = scope.get(table_name) if table_name else None
    map_rows = _normalize_grid(_used_rows(map_value)) if map_name is not None else []
    if map_rows and isinstance(table, dict) and _coordinates(table):
        # A cell without a distance keeps the map's character; a maze's 0 would read as one.
        return (map_name, map_rows), (table_name, [
            [distance if _is_number(distance := table.get((row, column))) else cell if isinstance(cell, str) else "\0" for column, cell in enumerate(cells)]
            for row, cells in enumerate(map_rows)
        ])
    if map_name is None or not _is_grid(table):
        return None
    table_rows = _normalize_grid(_used_rows(table))
    if not all(_is_number(cell) for row in table_rows for cell in row):
        return None
    return (map_name, map_rows), (table_name, table_rows)


# Values a distance table starts with for "not reached yet": `-1`, `INF`, `1e9`, `INT_MAX`.
INF_CONSTANTS = frozenset({
    10**9, 10**9 + 7, 10**18, 2**31 - 1, 2**63 - 1, 2**62, 0x3F3F3F3F, 0x3F3F3F3F3F3F3F3F, 10**9 * 2, 10**15, 10**17,
})


def _reached_rules(scopes: list[dict[str, Any]], picked: tuple[str, ...] = ()) -> tuple[tuple[str, str], ...]:
    """For each distance table, how it marks "not reached", from every step of the trace.

    Once the last `-1` is gone (every cell reached), the table alone would look like a
    "0 means unreached" table and the start (distance 0) would lose its mark; the rule found
    while the search ran holds to the end.
    """
    rules: dict[str, str] = {}
    measured: set[int] = set()
    for scope in scopes:
        for name in (*REACHED_GRID_NAMES, *picked):
            key, value = _scope_lookup(scope, name)
            if not isinstance(value, (list, dict)) or isinstance(value, _ObjectFields) or id(value) in measured:
                continue
            measured.add(id(value))
            value = list(value.values()) if isinstance(value, dict) else value
            # A table per cell, or (picked for a graph) one entry per vertex.
            cells = [cell for row in value for cell in (row if isinstance(row, list) else [row]) if _is_number(cell)]
            if any(cell < 0 for cell in cells):
                rules[key] = "negative"
            elif rules.get(key) != "negative" and any(_is_infinity(cell) for cell in cells):
                rules[key] = "infinity"
    return tuple(sorted(rules.items()))


def _reached_test(cells: list[Any], rule: str | None = None) -> Callable[[Any], bool] | None:
    """How to tell a reached cell in a distance table, from the value it starts with.

    `-1` (or any negative) or an `INF` constant marks "not reached", so 0 (the start)
    counts as reached. A table with neither (0 means unreached) marks only nonzero cells.
    `rule` is that choice made over the whole trace (`_reached_rules`). Anything else (not
    all numbers) cannot be read reliably and marks nothing.
    """
    numbers = [cell for cell in cells if _is_number(cell)]
    if not numbers or len(numbers) != len(cells):
        return None
    if rule in {"negative", "infinity"} and not any(numbers):
        # Still all zero: the table is not filled with its "not reached" value yet (before
        # `memset(dist, -1, ...)`), so nothing has been reached.
        return None
    if rule == "negative" or (rule is None and any(number < 0 for number in numbers)):
        return lambda cell: _is_number(cell) and cell >= 0
    if rule == "infinity" or (rule is None and any(_is_infinity(number) for number in numbers)):
        return lambda cell: _is_number(cell) and not _is_infinity(cell)
    return lambda cell: _is_number(cell) and cell != 0


def _is_infinity(value: Any) -> bool:
    if isinstance(value, float):
        return value == float("inf") or value >= 1e9 and value in {1e9, 1e18, 2e9}
    return _is_index(value) and abs(value) in INF_CONSTANTS


def _active_cells(
    scope: dict[str, Any],
    rows: int,
    columns: int,
    indexed: Iterable[tuple[str, str]] = (),
    guess: bool = True,
    code_roles: dict[tuple[str, str], str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[str], list[list[str]]]:
    """Cells the code is at (`row, col`, a pair `cur`), the names it read them from, a
    readout per coordinate pair (`row,col = (0, 1)`), also for one off the grid (`nr = -1`),
    which keeps the names out of Variables whether or not the cell is on the grid, and the
    name pairs themselves.

    `indexed` pairs come from the code (`a[rr][cc]`): they mark in the code's order whatever
    their names, and a name pattern below with the same two names is not used. Without `guess`
    (an algorithm was picked) they are the only ones. `code_roles`: which of them the code itself
    shows to be the cell taken from the queue, or one step from another cell."""
    # Code that walks with (c, r) uses c for the row, so nc/nr follow that order.
    new_cell = ("nc", "nr") if "c" in scope and "r" in scope else ("nr", "nc")
    patterns = (
        ("row", "col", "current"),
        ("i", "j", "scan"),
        ("c", "r", "current"),
        ("new_row", "new_col", "candidate"),
        (*new_cell, "candidate"),
        ("nx", "ny", "candidate"),
        ("wc", "wr", "candidate"),
        ("x", "y", "current"),
    )
    roles = {frozenset(pattern[:2]): pattern[2] for pattern in patterns}
    # `grid[x][y]` and `dist[x][y]` name one pair: one readout.
    by_code = [
        (row, column, (code_roles or {}).get((row, column)) or roles.get(frozenset((row, column)), "current"))
        for row, column in dict.fromkeys(indexed)
    ]
    taken = {frozenset(pair[:2]) for pair in by_code}
    patterns = (*by_code, *(pattern for pattern in patterns if guess and frozenset(pattern[:2]) not in taken))
    cells: list[dict[str, Any]] = []
    names: list[str] = []
    readouts: list[str] = []
    pairs: list[list[str]] = []
    seen: set[tuple[int, int, str]] = set()
    # A cell held as a pair: `pii now = q.front();`
    for name in ("now", "cur", "current", "cell", "top", "front", "u") if guess else ():
        value = scope.get(name)
        if (
            isinstance(value, list)
            and len(value) == 2
            and all(_is_index(item) for item in value)
            and 0 <= value[0] < rows
            and 0 <= value[1] < columns
        ):
            names.append(name)
            readouts.append(f"{name} = ({value[0]}, {value[1]})")
            seen.add((value[0], value[1], "current"))
            cells.append({"row": value[0], "column": value[1], "role": "current"})
            break
    for row_name, column_name, role in patterns:
        row, column = scope.get(row_name), scope.get(column_name)
        if not _is_index(row) or not _is_index(column):
            continue
        names.extend((row_name, column_name))
        pairs.append([row_name, column_name])
        inside = 0 <= row < rows and 0 <= column < columns
        readouts.append(f"{row_name},{column_name} = ({row}, {column}){'' if inside else ' off the grid'}")
        if not inside:
            continue
        marker = (row, column, role)
        if marker not in seen:
            cells.append({"row": row, "column": column, "role": role})
            seen.add(marker)
    return cells, names, readouts, pairs


def _frontier_cells(
    scope: dict[str, Any],
    rows: int,
    columns: int,
    picked: str | None = None,
) -> tuple[str | None, list[dict[str, int]]]:
    def cell_list(value: Any) -> bool:
        return isinstance(value, list) and all(
            isinstance(item, list) and len(item) == 2 and all(_is_index(part) for part in item)
            for item in value
        )

    if picked is not None:
        # Chosen before Run: that queue or stack only (a direction table `dir` is not one).
        frontier_name = picked if picked and cell_list(scope.get(picked)) else None
    else:
        frontier_name = next(
            (name for name in ("stack", "queue", "frontier", "q", "que", "st") if cell_list(scope.get(name))),
            None,
        ) or next(
            (name for name, value in scope.items() if value and cell_list(value)),
            None,
        )
    frontier = scope[frontier_name] if frontier_name else []
    cells = []
    for item in frontier[:MAX_VISUAL_ITEMS]:
        if (
            isinstance(item, list)
            and len(item) >= 2
            and isinstance(item[0], int)
            and isinstance(item[1], int)
            and 0 <= item[0] < rows
            and 0 <= item[1] < columns
        ):
            cells.append({"row": item[0], "column": item[1]})
    return frontier_name, cells


def _preferred_values(
    scope: dict[str, Any],
    preferred_names: Iterable[str],
) -> Iterable[tuple[str, Any]]:
    yielded: set[str] = set()
    for preferred in preferred_names:
        for name, value in scope.items():
            if name.lower() == preferred:
                yielded.add(name)
                yield name, value
    for name, value in scope.items():
        if name not in yielded:
            yield name, value


def _normalize_grid(value: list[Any]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for row in value:
        if isinstance(row, str):
            rows.append(list(row))
        elif isinstance(row, list):
            rows.append(row)
    return rows


def _used_rows(value: Any) -> Any:
    """Drop trailing empty rows: a C++ `char a[1005][1005]` only fills its first n rows.

    C++ character rows keep NUL for cells never written (`a[i][0]` of a 1-indexed
    grid) and lose trailing NULs, so those rows are padded back to one width.
    """
    if not isinstance(value, list):
        return value
    end = len(value)
    while end > 0 and value[end - 1] in ("", []):
        end -= 1
    rows = value[:end]
    if rows and all(isinstance(row, str) for row in rows) and any("\0" in row for row in rows):
        width = max(len(row) for row in rows)
        rows = [row.ljust(width, "\0") for row in rows]
    return rows


def _is_grid(value: Any) -> bool:
    # A set of pairs (`set<pair<int,int>>`, `{(r, c)}`) has no rows to line up.
    if isinstance(value, (_SetItems, _Words)):
        return False
    value = _used_rows(value)
    if not isinstance(value, list) or not value:
        return False
    if all(isinstance(row, str) and row for row in value):
        widths = {len(row) for row in value}
        return len(widths) == 1 and min(widths) >= 2
    if all(isinstance(row, list) and row for row in value):
        widths = {len(row) for row in value}
        return len(widths) == 1
    return False


def _is_char_grid(value: Any) -> bool:
    """Rows of characters: `vector<string> board`, `char g[N][M]`, `[list(input()) …]`."""
    return _is_grid(value) and all(isinstance(cell, str) for row in _normalize_grid(_used_rows(value)) for cell in row)


def _is_numeric_array(value: Any) -> bool:
    return _numeric_array_projection(value) is not None


def _numeric_array_projection(
    value: Any,
) -> tuple[list[int | float], list[Any] | None] | None:
    if not isinstance(value, list) or not value:
        return None
    if all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value):
        return list(value), None

    numbers: list[int | float] = []
    labels: list[Any] = []
    for item in value:
        # (value, label) pairs; longer rows are a matrix, drawn as a grid instead.
        if isinstance(item, list) and len(item) == 2:
            number, label = item[0], item[1]
        elif isinstance(item, dict) and "first" in item:
            number, label = item["first"], item.get("second")
        else:
            return None
        if not isinstance(number, (int, float)) or isinstance(number, bool):
            return None
        numbers.append(number)
        labels.append(label)
    return numbers, labels


def _is_bool_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, bool) for item in value)


def _is_flag_array(value: list[Any], numeric_nodes: list[int]) -> bool:
    """Distinguish `visited[node] = True` arrays from lists of visited nodes."""
    if not value:
        return False
    if all(isinstance(item, bool) for item in value):
        return True
    return (
        all(_is_index(item) and item in (0, 1) for item in value)
        and bool(numeric_nodes)
        and len(value) > max(numeric_nodes)
    )


def _adjacency_rows(value: Any, use: str | None = None) -> list[tuple[Any, list[Any]]] | None:
    """`(source, [target, ...])` per row of an adjacency list or dict, or of an adjacency matrix
    (`use`: the code asks `adj[u][v]`)."""
    if isinstance(value, _ObjectFields):
        return None
    if use == "matrix":
        if not _is_grid(value) or not all(isinstance(cell, (int, float)) for row in value for cell in row):
            return None
        rows = [
            (row, [column for column, cell in enumerate(cells) if cell and cell != -1 and not _is_infinity(cell)])
            for row, cells in enumerate(value)
        ]
        # `int adj[105][105]` is read up to 30 rows of 40: square as far as it is used.
        size = min(len(value), len(value[0]))
        return rows[:size] if not any(targets and (row >= size or targets[-1] >= size) for row, targets in rows) else None
    if isinstance(value, dict):
        rows = list(value.items())
    elif isinstance(value, list) and len(value) >= 2:
        rows = list(enumerate(value))
    else:
        return None
    if not rows or not all(isinstance(targets, list) for _, targets in rows):
        return None
    flattened = [target for _, targets in rows for target in targets]
    if isinstance(value, dict):
        # `{(0, 0): [(0, 1)]}` joins cells; `{"A": [("B", 5)]}` holds weights, which are not drawn.
        keys = {str(source) for source in value}
        if any(_vertex_id(target) is None or isinstance(target, list) and str(tuple(target)) not in keys for target in flattened):
            return None
        return [(source, [tuple(target) if isinstance(target, list) else target for target in targets]) for source, targets in rows]
    if isinstance(value, list) and not all(_is_index(target) and target >= 0 for target in flattened):
        return None
    return rows


# Names that announce an adjacency list even when every vertex has the same degree.
ADJACENCY_NAMES = frozenset({"graph", "g", "adj", "adjacency", "edges", "children", "child", "tree", "nbr", "nxt"})


def _is_adjacency(value: Any, name: str | None = None, use: str | None = None) -> bool:
    rows = _adjacency_rows(value, use)
    if rows is None:
        return False
    if isinstance(value, dict) or use == "matrix":
        return True
    targets = [target for _, row in rows for target in row]
    if not targets:
        return False
    # Read only as `g[r][c]`, a table whose rows repeat a number or name their own row is a maze of
    # 0s and 1s, not lists of neighbours.
    if use == "table" and any(len(set(row)) < len(row) or vertex in row for vertex, row in rows):
        return False
    if len({len(row) for _, row in rows}) > 1:
        return True
    # Rows of equal length are a numeric table (`ways[h][w]`, `cellEdge[r][c]`) unless the
    # name says graph and every value is a row index.
    return (name is None or name.lower() in ADJACENCY_NAMES or use == "neighbours") and max(targets) < len(value)
