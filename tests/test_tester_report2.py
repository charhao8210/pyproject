"""Fixes for the Python problems in the tester's second report, 2026-12-25 (numbers are the report's)."""

from pathlib import Path

import pytest

from app.chooser import membership_names, ranked_candidates, table_uses
from app.containers import container_kinds, container_windows, entry_text
from app.runner import run_debugger

GRID_BFS = """from collections import deque
{maze}
{seen}
q = deque([(0, 0)])
while q:
    r, c = q.popleft()
    for dr, dc in [(0, 1), (1, 0), (0, -1), (-1, 0)]:
        nr, nc = r + dr, c + dc
        if 0 <= nr < len(g) and 0 <= nc < len(g[0]) and {free} and (nr, nc) not in seen:
            {mark}
            q.append((nr, nc))
"""
SET = {"seen": "seen = {(0, 0)}", "mark": "seen.add((nr, nc))"}
DISTANCES = {"seen": "seen = {(0, 0): 0}", "mark": "seen[nr, nc] = seen[r, c] + 1"}
GRAPH_BFS = """{graph}
seen = {seen}
q = [{start!r}]
while q:
    u = q.pop(0)
    for v in g[u]:
        if v not in seen:
            {mark}
            q.append(v)
"""


def _drawn(code: str, algorithm: str = "other", stdin: str = "", **variables: str) -> list[dict]:
    result = run_debugger(code, stdin_text=stdin, choice={"algorithm": algorithm, "variables": variables})
    assert result["status"] == "completed", result["error"]
    return [step["visualization"] for step in result["steps"]]


def _edges(view: dict) -> set[str]:
    return {f"{edge['source']}-{edge['target']}" for edge in view["edges"]}


def _ticked(view: dict) -> set[tuple[int, int]]:
    return {(row, column) for row, cells in enumerate(view["visited"]) for column, cell in enumerate(cells) if cell}


def _first(code: str, slot: str, likely: bool = False) -> str | None:
    return next(iter(ranked_candidates(code, "python")[int(likely)][slot]), None)


# 1, 2. The same numbers are a maze, a matrix or neighbours: the code says which


@pytest.mark.parametrize("maze", ["g = [[0, 1, 0], [0, 0, 0], [1, 1, 0]]", "g = [[0, 1, 0], [0, 0, 0]]"])
def test_a_maze_of_numbers_named_g_is_a_grid_with_walls(maze: str) -> None:
    code = GRID_BFS.format(maze=maze, free="g[nr][nc] == 0", **DISTANCES)
    last = _drawn(code, "bfs", graph="g", queue="q", visited="seen", distance="seen")[-1]
    assert last["renderer"] == "grid" and {"row": 0, "column": 1} in last["walls"]
    # Distances on the cells reached, the start's 0 included; the wall's 1 would read as a distance.
    assert last["rows"][0] == [0, "#", 4] and last["rows"][1] == [1, 2, 3]
    assert (0, 0) in _ticked(last) and (0, 1) not in _ticked(last)


def test_a_cell_without_a_distance_is_blank_not_zero() -> None:
    code = GRID_BFS.format(maze="g = [[0, 0], [0, 0], [0, 0]]", free="g[nr][nc] == 0", **DISTANCES)
    first = next(view for view in _drawn(code, "bfs", graph="g", queue="q", distance="seen") if view.get("name") == "seen")
    assert first["rows"] == [[0, "\0"], ["\0", "\0"], ["\0", "\0"]]


@pytest.mark.parametrize("condition, wall", [
    ("if g[nr][nc] == 1:\n                continue", 1), ("if not g[nr][nc] and True:\n                q.append((nr, nc))", 1),
    ("if g[nr][nc] == 1 and True:\n                q.append((nr, nc))", 0),
])
def test_the_condition_says_which_number_is_the_wall(condition: str, wall: int) -> None:
    code = f"""g = [[1, 0], [0, 1], [1, 1]]
q = [(0, 0)]
while q and len(q) < 4:
    r, c = q.pop(0)
    for nr, nc in [(r, c + 1), (r + 1, c)]:
        if nr < 3 and nc < 2:
            {condition}
"""
    walls = _drawn(code, "bfs", graph="g", queue="q")[-1]["walls"]
    assert {(cell["row"], cell["column"]) for cell in walls} == {(r, c) for r, row in enumerate([[1, 0], [0, 1], [1, 1]]) for c, cell in enumerate(row) if cell == wall}


def test_a_maze_the_search_writes_to_has_no_guessed_walls() -> None:
    code = "g = [[1, 1], [0, 1]]\ndef dfs(r, c):\n    if r > 1 or c > 1 or g[r][c] == 0:\n        return\n    g[r][c] = 0\n    dfs(r + 1, c)\n    dfs(r, c + 1)\ndfs(0, 0)\n"
    assert all(not view.get("walls") for view in _drawn(code, "dfs", graph="g"))


MATRIX_BFS = """{name} = [[0, 1, 0, 0], [1, 0, 1, 0], [0, 1, 0, 1], [0, 0, 1, 0]]
vis = [False] * 4
q = [0]
while q:
    u = q.pop(0)
    vis[u] = True
    for v in range(4):
        if {name}[u][v] == 1 and not vis[v]:
            q.append(v)
"""


@pytest.mark.parametrize("name", ["adj", "mat"])
def test_an_adjacency_matrix_joins_only_its_ones(name: str) -> None:
    views = _drawn(MATRIX_BFS.format(name=name), "bfs", graph=name, queue="q", current="u", visited="vis")
    assert views[-1]["renderer"] == "graph"
    assert _edges(views[-1]) == {"0-1", "1-0", "1-2", "2-1", "2-3", "3-2"}
    assert {"source": "2", "target": "3"} in [view.get("checking") for view in views]


def test_table_uses_reads_the_code_not_the_name() -> None:
    assert table_uses(MATRIX_BFS.format(name="zz"), "python") == {"zz": "matrix"}
    enumerated = "for u in q:\n    for v, joined in enumerate(zz[u]):\n        if joined:\n            q.append(v)\n"
    assert table_uses(enumerated, "python") == {"zz": "matrix"}
    assert table_uses("def bfs(graph, u):\n    for v in graph[u]:\n        bfs(graph, v)\nbfs(friends, 0)\n", "python") == {"graph": "neighbours", "friends": "neighbours"}
    # A board filled row by row, or scanned by two loops, says nothing about neighbours.
    queens = "def solve(row):\n    for col in range(4):\n        if col not in used:\n            board[row][col] = 1\n            used.add(col)\n"
    assert table_uses(queens, "python") == {"board": "table"}
    histogram = "for r in range(3):\n    for c in range(3):\n        if t[r][c]:\n            high[c] += 1\n"
    assert table_uses(histogram, "python") == {"t": "table"}


def test_a_regular_graph_is_a_graph_under_any_name() -> None:
    code = GRAPH_BFS.format(graph="g = [[1, 2], [0, 2], [0, 1]]", seen="[0]", start=0, mark="seen.append(v)").replace("g[", "friends[").replace("g =", "friends =")
    last = _drawn(code, "bfs", graph="friends", queue="q", visited="seen")[-1]
    # `v not in seen`: the list holds the vertices themselves, not one flag per vertex.
    assert last["renderer"] == "graph" and sorted(last["visited"]) == ["0", "1", "2"]


# 3. A list used as a queue or stack keeps what the code says about the other variables


def test_the_popped_cell_is_current_with_a_list_as_the_queue() -> None:
    code = GRID_BFS.format(maze='g = ["..#.", "....", "#..."]', free='g[nr][nc] != "#"', **SET).replace("deque([(0, 0)])", "[(0, 0)]").replace("popleft()", "pop(0)")
    views = _drawn(code, "bfs", graph="g", queue="q", visited="seen")
    assert any(view.get("coordinates") == ["r,c = (1, 1)", "nr,nc = (1, 2)"] for view in views)
    assert sum(bool(view.get("active")) for view in views) > len(views) * 0.9


def test_an_index_is_marked_although_the_program_has_a_stack() -> None:
    code = "a = [1, 2, 3, 4]\nst = []\nfor i in range(len(a)):\n    st.append(a[i])\nfor i in range(len(a)):\n    a[i] = st.pop()\n"
    labels = [[marker["label"] for marker in view.get("markers", [])] for view in _drawn(code, "array", array="a")]
    assert labels.count(["i"]) > 10


# 4. Coordinates in a set


def test_a_set_of_cells_ticks_those_cells() -> None:
    code = GRID_BFS.format(maze='g = ["..#.", "....", "#..."]', free='g[nr][nc] != "#"', **SET)
    everywhere = {(r, c) for r in range(3) for c in range(4)} - {(0, 2), (2, 0)}
    assert _ticked(_drawn(code, "bfs", graph="g", queue="q", visited="seen")[-1]) == everywhere
    assert _ticked(_drawn(code)[-1]) == everywhere


# 5. Variables the chooser could not find


@pytest.mark.parametrize("code, slot, name", [
    ("def f(nums, target):\n    return nums[0]\nf(list(map(int, input().split())), 10)\n", "array", "nums"),
    ("class Solution:\n    def f(self, nums):\n        return len(nums)\nSolution().f([1, 2])\n", "array", "nums"),
    ("def f(nums):\n    return nums[0]\n", "array", "nums"),
    ("a = [0] + list(map(int, input().split()))\n", "array", "a"),
    ("st, out = [], []\nst.append(1)\nst.pop()\n", "stack", "st"),
    ("g = [[i + 1] if i < 29 else [] for i in range(30)]\n", "graph", "g"),
    ('m = ["." * 14 for _ in range(14)]\nvis = [[0] * 14 for _ in range(14)]\n', "graph", "m"),
    ("m = []\nfor _ in range(3):\n    m.append(list(input()))\nvis = [[0] * 3 for _ in range(3)]\n", "graph", "m"),
    ("m = [input().strip() for _ in range(3)]\n", "graph", "m"),
    ("def dfs(u, seen):\n    for v in g[u]:\n        dfs(v, seen)\ndfs(0, set())\n", "visited", "seen"),
])
def test_the_chooser_finds_the_variable(code: str, slot: str, name: str) -> None:
    assert _first(code, slot) == name


def test_a_parameter_is_offered_after_the_list_passed_to_it() -> None:
    code = "def bubble(arr):\n    arr[0] = 1\na = [3, 2]\nbubble(a)\n"
    assert ranked_candidates(code, "python")[0]["array"] == ["a", "arr"]
    # A list of pairs or letters is no map, and an object is no list.
    assert ranked_candidates('edges = []\nedges.append([1, 2])\npath = []\npath.append("A")\n', "python")[0]["graph"] == []
    assert "s" not in ranked_candidates("class S:\n    def pop(self):\n        pass\ns = S()\ns.pop()\n", "python")[0]["array"]


def test_a_parameter_is_drawn_with_its_indexes() -> None:
    code = "def two_sum(nums, target):\n    left, right = 0, len(nums) - 1\n    while left < right:\n        s = nums[left] + nums[right]\n        if s == target:\n            return left, right\n        if s < target:\n            left += 1\n        else:\n            right -= 1\nprint(two_sum([1, 3, 4, 6, 8, 11], 10))\n"
    views = _drawn(code, "array", array="nums")
    assert {"left", "right"} in [{marker["label"] for marker in view.get("markers", [])} for view in views]


# 6. Stacks and queues kept with index variables


def _contents(views: list[dict]) -> list[list[str]]:
    shown: list[list[str]] = []
    for view in views:
        entries = [entry["text"] for entry in view.get("entries", [])]
        if view.get("ready") and (not shown or shown[-1] != entries):
            shown.append(entries)
    return shown


@pytest.mark.parametrize("first, push, pop, empty", [
    ("-1", "top += 1\n    st[top] = x", "x = st[top]\n    top -= 1", "top >= 0"),
    ("0", "st[top] = x\n    top += 1", "top -= 1\n    x = st[top]", "top > 0"),
    ("0", "top = top + 1\n    st[top] = x", "x = st[top]\n    top = top - 1", "top > 0"),
])
def test_top_says_how_much_of_the_list_is_the_stack(first: str, push: str, pop: str, empty: str) -> None:
    code = f"st = [0] * 5\ntop = {first}\nfor x in [4, 7, 9]:\n    {push}\nwhile {empty}:\n    {pop}\n"
    views = _drawn(code, "stack", stack="st")
    shown = _contents(views)
    assert shown[0] == [] and ["9", "7", "4"] in shown and shown[-3:] == [["7", "4"], ["4"], []]
    assert not any(view.get("written") for view in views) and [2] in [view.get("added") for view in views]


def test_reading_the_top_marks_the_top() -> None:
    code = "st = [0] * 5\ntop = -1\nfor x in [4, 7]:\n    top += 1\n    st[top] = x\nprint(st[top])\ntop -= 1\n"
    steps = run_debugger(code, choice={"algorithm": "stack", "variables": {"stack": "st"}})["steps"]
    assert [step["visualization"]["reading"] for step in steps if step["line"] == 6] == [[1]]


@pytest.mark.parametrize("code", [
    "q = []\nhead = 0\nfor x in [4, 7]:\n    q.append(x)\nwhile head < len(q):\n    x = q[head]\n    head += 1\n",
    "q = [0] * 5\nhead = tail = 0\nfor x in [4, 7]:\n    q[tail] = x\n    tail += 1\nwhile head < tail:\n    x = q[head]\n    head += 1\n",
    "q = [0] * 5\nfront, rear = -1, -1\nfor x in [4, 7]:\n    rear += 1\n    q[rear] = x\nwhile front < rear:\n    front += 1\n    x = q[front]\n",
])
def test_head_says_what_is_left_in_the_queue(code: str) -> None:
    shown = _contents(_drawn(code, "queue", queue="q"))
    assert ["4", "7"] in shown and shown[-2:] == [["7"], []]


def test_a_stack_kept_in_an_object_follows_its_own_top() -> None:
    code = "class Stack:\n    def __init__(self):\n        self.data = [None] * 4\n        self.top = -1\n    def push(self, x):\n        self.top += 1\n        self.data[self.top] = x\n    def drop(self):\n        self.top -= 1\ns = Stack()\ns.push(5)\ns.push(6)\ns.drop()\n"
    assert _contents(_drawn(code, "stack", stack="s.data"))[-1] == ["5"]


def test_the_array_view_and_a_popped_list_keep_every_entry() -> None:
    code = "st = [0] * 3\ntop = -1\ntop += 1\nst[top] = 5\ntop -= 1\n"
    assert _drawn(code, "array", array="st")[-1]["values"] == [5, 0, 0]
    assert container_windows("i = 0\nwhile i < 3:\n    x = q[i]\n    i += 1\nq.pop(0)\n", "python") == {}


def test_a_search_with_a_head_index_boxes_only_what_waits() -> None:
    code = "g = [[1, 2], [0], [0]]\nvis = [False] * 3\nq = [0]\nhead = 0\nwhile head < len(q):\n    u = q[head]\n    head += 1\n    vis[u] = True\n    for v in g[u]:\n        if not vis[v]:\n            q.append(v)\n"
    assert _first(code, "queue") == "q"
    last = _drawn(code, "bfs", graph="g", queue="q", visited="vis")[-1]
    assert last["frontier"]["items"] == [] and last["container"]["size"] == 0


# 7, 9, 10, 16. Vertices


def test_vertices_named_by_letters_are_current_and_checked() -> None:
    code = GRAPH_BFS.format(graph='g = {"A": ["B", "C"], "B": ["D"], "C": ["D"], "D": []}', seen='{"A"}', start="A", mark="seen.add(v)")
    views = _drawn(code, "bfs", graph="g", queue="q", current="u", visited="seen")
    assert "B" in [view.get("current") for view in views]
    assert {"source": "B", "target": "D"} in [view.get("checking") for view in views]


@pytest.mark.parametrize("seen, mark, labels", [
    ("{0: 0}", "seen[v] = seen[u] + 1", {"0": 0, "1": 1, "2": 2}),
    ("{0: True}", "seen[v] = True", {"0": True, "1": True, "2": True}),
    ("{0: None}", "seen[v] = u", {"1": 0, "2": 1}),
])
def test_a_dict_marks_the_vertices_it_has(seen: str, mark: str, labels: dict) -> None:
    code = GRAPH_BFS.format(graph="g = [[1], [0, 2], [1], []]", seen=seen, start=0, mark=mark)
    assert _first(code, "visited", likely=True) == "seen"
    last = _drawn(code, "bfs", graph="g", queue="q", visited="seen", distance="seen")[-1]
    assert last["visited"] == ["0", "1", "2"] and last["labels"]["values"] == labels
    choice = {"algorithm": "bfs", "variables": {"graph": "g", "queue": "q", "visited": "seen", "distance": "seen"}}
    assert run_debugger(code, choice=choice)["algorithm"]["choice"]["variables"] == ["g", "q", "seen"]


def test_a_dict_filled_beforehand_marks_only_what_was_set() -> None:
    for first, then in (("False", "True"), ("-1", "1"), ("0", "1")):
        code = f"g = {{1: [2], 2: [1], 3: []}}\nd = {{v: {first} for v in g}}\nd[2] = {then}\nx = 1\n"
        assert _drawn(code, "bfs", graph="g", visited="d")[-1]["visited"] == ["2"]


def test_one_dict_is_offered_for_visits_and_distances() -> None:
    code = GRAPH_BFS.format(graph="g = {0: [1], 1: []}", seen="{0: 0}", start=0, mark="seen[v] = 1").replace("seen", "dist")
    slots, likely = ranked_candidates(code, "python")
    assert likely["visited"] == likely["distance"] == ["dist"] and "g" not in slots["distance"]
    assert membership_names(code, "python") == {"dist"}
    script = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'slot === "distance" && name === variables.visited' in script


def test_a_vertex_without_edges_is_drawn() -> None:
    code = "g = [[1], [0], [3, 4], [2], [2], []]\nvis = [False] * 6\ndef dfs(u):\n    vis[u] = True\n    for v in g[u]:\n        if not vis[v]:\n            dfs(v)\nfor s in range(6):\n    if not vis[s]:\n        dfs(s)\n"
    views = _drawn(code, "dfs", graph="g", current="u", visited="vis")
    assert all(view["nodes"] == ["0", "1", "2", "3", "4", "5"] for view in views if view.get("ready"))
    assert "5" in [view.get("current") for view in views]
    # `for n in g[u]` makes n a vertex, not the count; row 0 of a 1-indexed graph is no vertex.
    assert _drawn("g = [[1], [0], []]\nfor u in range(3):\n    for n in g[u]:\n        pass\n", "dfs", graph="g")[-1]["nodes"] == ["0", "1", "2"]
    assert _drawn("g = [[], [2], [1], []]\nx = 1\n", "dfs", graph="g")[-1]["nodes"] == ["1", "2", "3"]
    assert _drawn("n = 3\ng = [[] for _ in range(20)]\ng[1].append(2)\nx = 1\n", "dfs", graph="g")[-1]["nodes"] == ["1", "2", "3"]


def test_vertices_are_in_number_order() -> None:
    code = "g = [[(i + 1) % 12] for i in range(12)]\nx = 1\n"
    assert _drawn(code, "bfs", graph="g")[-1]["nodes"] == [str(vertex) for vertex in range(12)]


def test_neighbours_that_are_pairs_do_not_break_the_answer() -> None:
    weighted = 'g = {"A": [("B", 5)], "B": []}\nx = 1\n'
    assert not _drawn(weighted, "bfs", graph="g")[-1]["ready"]
    cells = _drawn("g = {(0, 0): [(0, 1)], (0, 1): []}\nu = (0, 0)\nx = 1\n", "bfs", graph="g", current="u")[-1]
    assert cells["nodes"] == ["(0, 0)", "(0, 1)"] and cells["current"] == "(0, 0)"


# 8, 12. Boards and tables under Other


def test_printing_a_board_keeps_drawing_the_board() -> None:
    code = 'b = [["-"] * 3 for _ in range(3)]\nfor r, c in [(1, 1), (0, 0)]:\n    b[r][c] = "O"\nfor row in b:\n    print(*row)\n'
    views = [view for view in _drawn(code) if view.get("ready")]
    assert views and {(view["renderer"], view["name"], len(view["rows"][0])) for view in views} == {("grid", "b", 3)}


def test_a_table_two_columns_wide_is_a_table() -> None:
    code = "m = [[1, 2, 3], [4, 5, 6]]\nt = [[0] * 2 for _ in range(3)]\nfor r in range(2):\n    for c in range(3):\n        t[c][r] = m[r][c]\n"
    last = _drawn(code)[-1]
    assert (last["renderer"], last["name"], last["rows"]) == ("grid", "t", [[1, 4], [2, 5], [3, 6]])
    pairs = "a = [[3, 1], [1, 2], [2, 3]]\nfor i in range(3):\n    for j in range(2):\n        if a[j][0] > a[j + 1][0]:\n            a[j], a[j + 1] = a[j + 1], a[j]\n"
    assert _drawn(pairs)[-1]["renderer"] == "array"


def test_auto_draws_a_maze_of_numbers_and_a_matrix_too() -> None:
    maze = GRID_BFS.format(maze="g = [[0, 1, 0], [0, 0, 0], [1, 1, 0]]", free="g[nr][nc] == 0", **SET)
    assert {view["renderer"] for view in _drawn(maze) if view.get("ready")} == {"grid"}
    assert _edges(_drawn(MATRIX_BFS.format(name="adj"))[-1]) == {"0-1", "1-0", "1-2", "2-1", "2-3", "3-2"}


# 11. No list of flags is a queue


def test_the_list_a_search_loops_on_is_the_queue() -> None:
    code = "g = [[1], [0]]\nvisited = [False] * 2\nmark = [False for _ in g]\ncur = [0]\nwhile cur:\n    nxt = []\n    for u in cur:\n        for v in g[u]:\n            nxt.append(v)\n    cur = nxt\n"
    slots, likely = ranked_candidates(code, "python")
    assert slots["queue"][0] == "cur" and not {"visited", "mark"} & set(slots["queue"])
    assert likely["visited"][0] == "visited"


# 13. Link fields


@pytest.mark.parametrize("field", ["nxt", "link", "next_node", "_next"])
def test_a_link_under_another_name_is_followed(field: str) -> None:
    code = f"class Node:\n    def __init__(self, val):\n        self.val = val\n        self.{field} = None\nhead = Node(1)\nhead.{field} = Node(2)\ncur = head\nwhile cur:\n    cur = cur.{field}\n"
    assert _first(code, "node") == "head"
    for algorithm, variables in (("linked_list", {"node": "head"}), ("other", {})):
        last = _drawn(code, algorithm, **variables)[-1]
        assert [item["text"] for item in last["rows"][0]["items"]] == ["1", "2"] and last["nulls"] == ["cur"]


def test_a_link_that_is_text_is_no_pointer() -> None:
    code = 'class Page:\n    def __init__(self, link):\n        self.link = link\np = Page("http://a")\na = [2, 1]\nx = 1\n'
    assert {view["renderer"] for view in _drawn(code)} != {"linked_list"}


# 14, 15. Queues and stacks


def test_a_list_filled_from_its_front_is_drawn_from_its_front() -> None:
    queue = 'q = []\nfor c in "abc":\n    q.insert(0, c)\nwhile q:\n    x = q[-1]\n    q.pop()\n'
    assert container_kinds(queue, "python") == {"q": "queue"}
    steps = run_debugger(queue, choice={"algorithm": "queue", "variables": {"queue": "q"}})["steps"]
    views = [step["visualization"] for step in steps]
    assert _contents(views)[3:6] == [["'a'", "'b'", "'c'"], ["'b'", "'c'"], ["'c'"]]
    assert [2] in [view.get("added") for view in views] and not any(view.get("written") for view in views)
    assert next(step["visualization"]["reading"] for step in steps if step["line"] == 5) == [0]
    stack = 'st = []\nfor c in "abc":\n    st.insert(0, c)\nst.pop(0)\nx = 1\n'
    assert container_kinds(stack, "python") == {"st": "stack"}
    assert _contents(_drawn(stack, "stack", stack="st"))[-2:] == [["'c'", "'b'", "'a'"], ["'b'", "'a'"]]
    both = "from collections import deque\nd = deque()\nd.append(1)\nd.appendleft(2)\nd.popleft()\n"
    assert container_kinds(both, "python") == {"d": "queue"}


def test_a_dict_in_a_queue_shows_its_plain_fields() -> None:
    assert entry_text({"name": "A", "t": 3}, "python") == "{name: 'A', t: 3}"
    assert entry_text({"val": 1, "left": {"val": 2}}, "python") == "{val: 1, …}"
    assert entry_text({}, "python") == "{}"
    assert entry_text({str(key): key for key in range(9)}, "python").endswith("4: 4, …}")
