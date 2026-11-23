# Current Vertex Slot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** BFS / DFS / Shortest path get an optional chooser slot 「現在走到哪個點？」; the graph's Current vertex then comes only from that variable.

**Architecture:** `chooser.py` gains slot `current` (candidates = integer single values, likely = neighbour-loop vertices then `u/node/…`), `/api/candidates` also returns the character maps so the page can hide the slot for mazes; `analyzer._choice_plan` passes `current` in picks, and `_graph_visualization` uses only it when picks exist; `app.js` adds the row.

**Tech Stack:** Python 3 / FastAPI, vanilla JS, pytest.

**Spec:** `docs/superpowers/specs/2026-11-23-current-vertex-slot-design.md`

## Global Constraints

- Slot id `current`; question `現在走到哪個點？`; hint `這個點會塗黃`; optional (「不用」 = no Current mark).
- Slot appears for `bfs`, `dfs`, `shortest_path` only, right after the `graph` slot.
- With a choice, Current never comes from name guessing (neither the `u/node/…` list nor `_checking_edge`'s fallback). Without a choice (Other) behaviour is unchanged.
- `checking` (the edge being examined) keeps its current lookup.
- Mazes (graph pick is a character map, shape `rows`) do not show the slot.
- No commits unless the user asks.

## Review Focus

- Picked `x` is out of scope (still in `main`): no Current, no error → test in Task 2.
- Picked 「不用」 while a variable named `u` exists: no Current → test in Task 2.
- `main` / function names (`signed main()` is classified `plain`) must not be candidates → assert in Task 1.
- Saved choices from before this change (no `current` key) still run: `_choice_plan` reads `picked.get("current", "")` → covered by existing chooser tests.
- Python BFS `u = q.popleft()` must offer `u` → test in Task 1.

---

### Task 1: Candidates for the `current` slot

**Files:**
- Modify: `app/chooser.py` (CHOICES, SLOTS, OPTIONAL_SLOTS, `_FITS`, `_PREFERRED`, `_cpp_shapes`, `_python_shapes`; new `neighbour_loops`, `character_maps`)
- Modify: `app/analyzer.py` (move `_NEIGHBOUR_LOOPS`/`_neighbour_loops` out, import `neighbour_loops` from `.chooser`)
- Modify: `app/main.py:58-62` (response adds `maps`)
- Test: `tests/test_chooser.py`

**Interfaces:**
- Produces: `chooser.neighbour_loops(source: str) -> tuple[tuple[str, str], ...]` (moved verbatim from `analyzer._neighbour_loops`); `chooser.character_maps(source: str, language: str) -> list[str]`; shape `"int"` in `_cpp_shapes`/`_python_shapes`; slot `current` in `ranked_candidates`; `/api/candidates` → `{"slots", "likely", "maps"}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_chooser.py`

```python
def test_current_slot_offers_integers_with_the_looped_vertex_first() -> None:
    slots, likely = ranked_candidates(CPP_DFS_X, "cpp")   # the user's program: dfs(int x, int lt), for(int i: v[x])
    assert slots["current"][0] == "x"
    assert {"lt", "i", "n", "a", "b"} <= set(slots["current"])
    assert "main" not in slots["current"] and "v" not in slots["current"]
    assert likely["current"] == ["x"]

def test_python_bfs_offers_the_popped_vertex() -> None:
    slots, likely = ranked_candidates("from collections import deque\ng=[[1],[0]]\nq=deque([0])\nwhile q:\n    u = q.popleft()\n    for v in g[u]:\n        pass\n", "python")
    assert "u" in slots["current"] and likely["current"][0] == "u"

def test_the_candidates_endpoint_lists_character_maps() -> None:
    code = "#include <bits/stdc++.h>\nchar s[5][5];\nint main(){int x=0; s[x][0]='#';}\n"
    response = TestClient(app).post("/api/candidates", json={"code": code, "language": "cpp"})
    assert response.json()["maps"] == ["s"]
```
Also add `"current": []` to the dict in `test_broken_code_has_no_candidates`.

- [ ] **Step 2: Run** `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_chooser.py` → the new tests FAIL (`KeyError: 'current'`).

- [ ] **Step 3: Implement**
  - `CHOICES`: append `"current"` after `"graph"` for bfs, dfs, shortest_path; `SLOTS` += `"current"`; `OPTIONAL_SLOTS` += the three `(alg, "current")`.
  - `_FITS["current"] = ("int",)`; `_PREFERRED["current"] = ("u", "node", "current", "vertex", "now", "cur")`.
  - `_cpp_shapes`: `classify_type` kind `plain` with no dimensions, base type an integer (not char/bool/float/double/pair), and the declaration line not `name (` (a function) → `"int"`.
  - `_python_shapes`: `def` parameters, `for` Name targets, and Name assignments whose `_python_shape` is None and whose value is not a str constant → `"int"` (first seen wins, as now).
  - In `ranked_candidates`, for slot `current`, `used_as` is 0 for names in `[vertex for _, vertex in neighbour_loops(source)]`, and those sort first in source order.
  - `character_maps`: names whose shape is `rows`.

- [ ] **Step 4: Run** the full chooser file and `tests/test_analyzer.py` → PASS.

---

### Task 2: Draw Current from the picked variable only

**Files:**
- Modify: `app/analyzer.py` (`_choice_plan` plan dict; the two `picks` dicts at the `("visited", "distance", "frontier")` tuples; `_graph_visualization` current/checking block)
- Test: `tests/test_chooser.py`

**Interfaces:**
- Consumes: slot `current` from Task 1 (`choice["variables"]["current"]`).
- Produces: `picks["current"]: str` ("" = none).

- [ ] **Step 1: Write the failing tests** (C++ ones skip without g++/gdb like the other C++ tests; use the user's program and stdin `4\n1 2\n4 2\n3 1\n`)

```python
def test_picked_current_vertex_is_drawn():
    result = run_debugger(CPP_DFS_X, language="cpp", stdin_text=STDIN, choice={"algorithm": "dfs", "variables": {"graph": "v", "current": "x"}})
    currents = [s["visualization"].get("current") for s in result["steps"] if s["function"] == "dfs"]
    assert currents[:2] == ["1", "1"] and "2" in currents and "4" in currents
    main_steps = [s for s in result["steps"] if s["function"] == "main" and s["line"] < 36]
    assert all(s["visualization"].get("current") is None for s in main_steps)   # x out of scope

def test_no_current_when_opted_out():
    # Python DFS with a variable named `u`: 「不用」 marks nothing.
    result = run_debugger(PY_DFS_U, choice={"algorithm": "dfs", "variables": {"graph": "g", "current": ""}})
    assert all(s["visualization"].get("current") is None for s in result["steps"] if s.get("visualization"))
```

- [ ] **Step 2: Run** them → FAIL.
- [ ] **Step 3: Implement** — plan dict gets `"current": picked.get("current", "")`; both picks tuples add `"current"`; in `_graph_visualization`, when `picks is not None`: `current_name = picks.get("current") or None`, kept only if its scope value is an index and a node, and `checking` must not fill `current` (skip the `checking["from_name"]` fallback). Without picks: unchanged.
- [ ] **Step 4: Run** the full suite `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` → all pass.

---

### Task 3: The chooser row

**Files:**
- Modify: `app/static/app.js` (`CHOICE_SLOTS` bfs/dfs/shortest_path; `renderChooserSlots`; `refreshCandidates` stores `payload.maps` in `state.maps`)
- Modify: `CLAUDE.md` (chooser slots line and graph current line)
- Test: `tests/test_frontend_contract.py`

- [ ] **Step 1: Failing test** — extend `test_chooser_slots_are_plain_questions_with_an_opt_out`: `"現在走到哪個點？"` and `"這個點會塗黃"` and `state.maps` in script.
- [ ] **Step 2: Implement** — row `{slot: "current", question: "現在走到哪個點？", hint: "這個點會塗黃", optional: true}` after each `graph` row; in `renderChooserSlots`, the `current` row is skipped (value "") when `state.maps` includes `state.choice.variables.graph`; it pre-fills from `state.likely.current`, else 「不用」 (existing logic); changing the graph select re-renders the rows so the current row follows it.
- [ ] **Step 3: Verify** — `node --check app\static\app.js`, contract tests pass, then start the app (port 8765), paste the user's program, pick DFS: the row shows `x`; Run; step into `dfs` line 13: node 1 yellow. Screenshot it. Pick a char-map BFS program: no row.
- [ ] **Step 4: Update CLAUDE.md** slot list (`BFS = graph, current?, queue, …`) and the graph current-vertex line (choice → picked only).
