"""Algorithm chooser (design approved 2026-11-11): the user picks what the program does before
Run; the code pre-fills each slot's variables, and the chosen algorithm is drawn as picked."""

import shutil

import pytest
from fastapi.testclient import TestClient

from app.chooser import character_maps, ranked_candidates, slot_candidates
from app.main import app
from app.runner import run_debugger

CPP_DFS_X = r"""#pragma GCC target("popcnt")
#include <bits/stdc++.h>
using namespace std;
#define int long long
const int maxn=1e6+10;
const int mod=998244353;


int n, a, b;
vector<int> v[maxn];

void dfs(int x, int lt){
  cout<<x<<" ";
  for(int i: v[x] ){
    if(i==lt)  continue;
    dfs(i, x);
    cout<<x<<" ";
  }

}


signed main() {
  ios_base::sync_with_stdio(0);
  cin.tie(0); cout.tie(0);

  cin>>n;
  for(int i=1; i<n; i++){
    cin>>a>>b;
    v[a].push_back(b);
    v[b].push_back(a);
  }
  for(int i=1; i<=n; i++){
    sort(v[i].begin(),v[i].end());
  }
  dfs(1, 1);

  return 0;
}
"""

PY_BFS = """
n = 4
graph = [[1, 2], [0, 3], [0], [1]]
dist = [-1] * n
best = [0] * n
q = [0]
dist[0] = 0
while q:
    u = q.pop(0)
    for v in graph[u]:
        if dist[v] == -1:
            dist[v] = dist[u] + 1
            best[v] = best[u] + 10
            q.append(v)
"""

PY_SORT = """a = [5, 1, 4]
b = [9, 3, 7, 2]
for i in range(len(b)):
    for j in range(len(b) - 1 - i):
        if b[j] > b[j + 1]:
            b[j], b[j + 1] = b[j + 1], b[j]
"""

CPP_DECLARATIONS = """#include <bits/stdc++.h>
using namespace std;
struct Node { int val; Node *next; };
int n, m;
vector<vector<int>> g;
int dis[100005];
vector<int> adj[100];
vector<string> maze;
int main() {
    vector<int> a(n);
    stack<int> st;
    queue<pair<int, int>> q;
    long long arr[10];
    char grid[5][5];
    Node *head = nullptr;
    priority_queue<int> pq;
    return 0;
}
"""


def test_python_slots_are_filled_from_the_code() -> None:
    slots = slot_candidates(PY_BFS, "python")
    assert slots["graph"][0] == "graph"
    assert slots["queue"][0] == "q"
    assert slots["distance"][0] == "dist" and "best" in slots["distance"]
    # Lists of lists are offered too (mvp-test-issues #6), after the 1D lists.
    assert "dist" in slots["array"] and slots["array"][-1] == "graph"
    assert slots["node"] == []


def test_python_node_variables_fill_the_linked_list_slot() -> None:
    code = "class Node:\n    def __init__(self, v):\n        self.val = v\n        self.next = None\n\nhead = None\nhead = Node(1)\ncur = head.next\n"
    assert slot_candidates(code, "python")["node"] == ["head", "cur"]


def test_cpp_slots_are_filled_from_declarations() -> None:
    slots = slot_candidates(CPP_DECLARATIONS, "cpp")
    assert slots["graph"][0] == "g" and {"adj", "maze", "grid"} <= set(slots["graph"])
    assert {"a", "dis", "arr"} <= set(slots["array"][:3]) and "g" in slots["array"][3:]
    assert slots["queue"][0] == "q" and "pq" not in slots["queue"]
    assert slots["stack"][0] == "st"
    assert slots["distance"][0] == "dis"
    assert slots["node"] == ["head"]
    assert not {"n", "m", "main"} & {name for slot, names in slots.items() if slot != "current" for name in names}
    assert "main" not in slots["current"]


def test_characters_fill_the_array_slot() -> None:
    cpp = CPP_DECLARATIONS.replace("int main() {", "string word;\nchar name[20];\nint main() {")
    assert {"maze", "grid", "word", "name"} <= set(slot_candidates(cpp, "cpp")["array"])
    py = 's = input()\nt = "abc"\ng = [list(input()) for _ in range(2)]\nboard = ["ab", "cd"]\n'
    assert {"s", "t", "g", "board"} <= set(slot_candidates(py, "python")["array"])


PY_CHARS = """board = ["S0#", "0#E"]
board[0] = "S1#"
s = "hey"
s = s + "!"
"""


def test_array_simulation_draws_characters_one_per_cell() -> None:
    # Approved 2026-11-18 (mockup char-array.png, option A).
    grids = _ready(run_debugger(PY_CHARS, choice={"algorithm": "array", "variables": {"array": "board"}}))
    assert grids and all(view["renderer"] == "grid" and view["plain"] and view["walls"] == [] for view in grids)
    assert [{"row": 0, "column": 1}] in [view["written"] for view in grids]
    cells = _ready(run_debugger(PY_CHARS, choice={"algorithm": "array", "variables": {"array": "s"}}))
    assert cells and all(view["renderer"] == "cells" for view in cells)
    assert cells[-1]["values"] == ["h", "e", "y", "!"]
    assert [3] in [view.get("added") for view in cells]


PY_BOARD = """board = [[0, 1, 0], [0, 0, 0], [1, 0, 0]]
visited = [[0] * 3 for _ in range(3)]
q = [[0, 0]]
visited[0][0] = 1
x, y = 0, 0
board[1][1] = 5
board[1][2] = 6
"""


def test_a_picked_number_table_is_a_plain_grid_and_nothing_is_guessed_by_name() -> None:
    # User's choices 2026-11-19: Array simulation draws a 2D number table as a plain grid
    # (mockup grid-plain.png), and once an algorithm is picked no view guesses visited, the
    # frontier, or a Current cell from names (`visited`, `q`, `x, y`).
    steps = run_debugger(PY_BOARD, choice={"algorithm": "array", "variables": {"array": "board"}})["steps"]
    grids = [view for step in steps for view in (step["visualization"], step["views"].get("grid:board", {})) if view.get("ready")]
    assert grids and all(view["renderer"] == "grid" for view in grids)
    assert all(view["plain"] for view in _ready({"steps": steps}))
    assert any(view["rows"][1][1] == 5 for view in grids)
    for view in grids:
        assert not any(cell for row in view["visited"] for cell in row)
        assert view["frontier"] == [] and view["active"] == [] and view["coordinates"] == []
    ragged = run_debugger("g = [[1], [0, 2], []]\nx = 1\n", choice={"algorithm": "array", "variables": {"array": "g"}})
    assert all(view["renderer"] == "cells" for view in _ready(ragged))


def test_without_a_pick_the_grid_still_guesses_but_leaves_the_queue_to_variables() -> None:
    view = run_debugger(PY_BOARD)["steps"][-2]["views"]["grid:board"]
    assert view["frontier"] == [{"row": 0, "column": 0}] and "q" not in view["uses"]
    assert "x,y = (0, 0)" in view["coordinates"]


def test_broken_code_has_no_candidates() -> None:
    assert slot_candidates("def broken(:\n", "python") == {
        "array": [], "graph": [], "queue": [], "stack": [], "node": [], "distance": [], "visited": [], "current": [],
    }


def test_the_candidates_endpoint() -> None:
    response = TestClient(app).post("/api/candidates", json={"code": PY_SORT, "language": "python"})
    assert response.status_code == 200
    assert response.json()["slots"]["array"] == ["a", "b"]


def _ready(result):
    return [step["visualization"] for step in result["steps"] if step["visualization"].get("ready")]


def test_a_chosen_array_is_drawn_whatever_the_guess_would_be() -> None:
    result = run_debugger(PY_SORT, choice={"algorithm": "sorting", "variables": {"array": "a"}})
    views = _ready(result)
    assert views and all(view["renderer"] == "array" and view["name"] == "a" for view in views)
    assert result["algorithm"]["choice"] == {"algorithm": "sorting", "label": "Sorting", "variables": ["a"]}
    assert result["algorithm"]["name"] == "Sorting"


def test_bfs_draws_the_chosen_graph_with_the_chosen_queue_above() -> None:
    result = run_debugger(PY_BFS, choice={"algorithm": "bfs", "variables": {"graph": "graph", "queue": "q"}})
    views = _ready(result)
    assert views and all(view["renderer"] == "graph" for view in views)
    assert any((view.get("container") or {}).get("name") == "q" for view in views)
    assert result["algorithm"]["choice"]["variables"] == ["graph", "q"]


def test_dfs_without_a_stack_draws_the_graph_alone() -> None:
    result = run_debugger(PY_BFS, choice={"algorithm": "dfs", "variables": {"graph": "graph", "stack": ""}})
    views = _ready(result)
    assert views and not any(view.get("container") for view in views)


def test_bfs_distance_labels_vertices_with_the_chosen_array() -> None:
    result = run_debugger(PY_BFS, choice={"algorithm": "bfs", "variables": {"graph": "graph", "distance": "best"}})
    labelled = [view for view in _ready(result) if view.get("labels")]
    assert labelled and all(view["labels"]["name"] == "best" for view in labelled)


def test_a_chosen_variable_without_data_says_so_instead_of_guessing() -> None:
    result = run_debugger(PY_SORT, choice={"algorithm": "stack", "variables": {"stack": "zz"}})
    assert all(step["visualization"].get("missing") == "zz" and not step["visualization"].get("ready") for step in result["steps"])
    empty = run_debugger(PY_SORT, choice={"algorithm": "linked_list", "variables": {"node": ""}})
    assert all(step["visualization"].get("missing") == "" for step in empty["steps"])


def test_recursion_choice_draws_the_recursion_tree() -> None:
    code = "def f(n):\n    if n < 2:\n        return n\n    return f(n - 1) + f(n - 2)\n\nx = f(3)\n"
    result = run_debugger(code, choice={"algorithm": "recursion", "variables": {}})
    assert {view["renderer"] for view in _ready(result)} == {"recursion_tree"}


def test_other_keeps_the_guess() -> None:
    guessed = run_debugger(PY_SORT)
    other = run_debugger(PY_SORT, choice={"algorithm": "other", "variables": {}})
    assert [step["visualization"] for step in other["steps"]] == [step["visualization"] for step in guessed["steps"]]
    assert "choice" not in other["algorithm"]


def test_the_debug_endpoint_takes_a_choice() -> None:
    response = TestClient(app).post(
        "/api/debug",
        json={"code": PY_SORT, "language": "python", "choice": {"algorithm": "sorting", "variables": {"array": "a"}}},
    )
    assert response.status_code == 200
    assert response.json()["algorithm"]["choice"]["label"] == "Sorting"
    bad = TestClient(app).post("/api/debug", json={"code": PY_SORT, "choice": {"algorithm": "nope"}})
    assert bad.status_code == 422


requires_cpp = pytest.mark.skipif(
    not (shutil.which("g++") and shutil.which("gdb")),
    reason="g++ and gdb are required for C++ tracing tests",
)


@requires_cpp
def test_a_cpp_choice_is_drawn() -> None:
    code = """#include <bits/stdc++.h>
using namespace std;
int main() {
    vector<int> a = {5, 1, 4};
    vector<int> b = {9, 3, 7};
    sort(b.begin(), b.end());
    return 0;
}
"""
    result = run_debugger(code, language="cpp", choice={"algorithm": "array", "variables": {"array": "a"}})
    views = _ready(result)
    assert views and all(view["name"] == "a" for view in views)


@requires_cpp
def test_a_cpp_vector_of_strings_is_drawn_one_character_per_cell() -> None:
    code = """#include <bits/stdc++.h>
using namespace std;
int main() {
    vector<string> board = {"S0#20", "00#10"};
    board[1][1] = '2';
    return 0;
}
"""
    views = _ready(run_debugger(code, language="cpp", choice={"algorithm": "array", "variables": {"array": "board"}}))
    assert views and all(view["renderer"] == "grid" and view["plain"] and view["walls"] == [] for view in views)
    assert [{"row": 1, "column": 1}] in [view["written"] for view in views]
    assert views[-1]["rows"][1] == ["0", "2", "#", "1", "0"]


def test_the_page_has_the_chooser() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = (root / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    script = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="algorithm-chooser"' in page and 'id="chooser-run-button"' in page
    assert "const ALGORITHM_CHOICES" in script and '"/api/candidates"' in script
    assert "choice: state.choice" in script and "Run as " in script
    # A DFS stack is drawn beside the graph like a BFS queue (upright in both layouts).
    assert 'view.renderer === "stack" ? stackBody(view) : side ? queueColumn(view) : queueBody(view)' in script
    assert '"picked before Run"' in (root / "app" / "static" / "terms.js").read_text(encoding="utf-8")
    assert "Run as" in (root / "app" / "templates" / "help.html").read_text(encoding="utf-8")


# Chooser slots (approved 2026-11-17, mockup chooser-slots-2.png): optional slots ("visited",
# "distance") pre-fill only from a likely name, and a pick is drawn whatever its name.

PY_MAZE_BFS = """grid = ["#...", "#.#.", "...."]
b = [[0] * 4 for _ in range(3)]
step = [[-1] * 4 for _ in range(3)]
dirs = [[0, 1], [1, 0], [0, -1], [-1, 0]]
todo = [[0, 1]]
b[0][1] = 1
step[0][1] = 0
while todo:
    r, c = todo.pop(0)
    for dr, dc in dirs:
        nr, nc = r + dr, c + dc
        if 0 <= nr < 3 and 0 <= nc < 4 and grid[nr][nc] == "." and not b[nr][nc]:
            b[nr][nc] = 1
            step[nr][nc] = step[r][c] + 1
            todo.append([nr, nc])
"""


def test_a_map_ranks_first_and_optional_slots_guess_only_likely_names() -> None:
    slots, likely = ranked_candidates(PY_MAZE_BFS, "python")
    assert slots["graph"][0] == "grid"
    assert "b" in slots["visited"] and likely["visited"] == []
    assert likely["distance"] == ["step"]
    assert likely["queue"] == ["todo"]


def test_bfs_ticks_the_picked_visited_table_and_boxes_the_picked_queue() -> None:
    choice = {"graph": "grid", "queue": "todo", "visited": "b", "distance": "step"}
    views = _ready(run_debugger(PY_MAZE_BFS, choice={"algorithm": "bfs", "variables": choice}))
    assert views and all(view["renderer"] == "grid" for view in views)
    last = views[-1]
    ticked = {(r, c) for r, row in enumerate(last["visited"]) for c, cell in enumerate(row) if cell}
    assert (0, 1) in ticked and (2, 0) in ticked and (1, 2) not in ticked
    # The distance table is written on the map's open cells; walls keep their `#`.
    assert last["rows"][0][3] == 2 and last["rows"][0][0] == "#"
    boxed = [view for view in views if view["frontier"]]
    assert boxed and all({(cell["row"], cell["column"]) for cell in view["frontier"]} <= {(r, c) for r in range(3) for c in range(4)} for view in boxed)
    # `dirs` holds pairs too, but only the picked queue is the frontier.
    assert all(view["queue"] is None or view["queue"]["name"] == "todo" for view in views)


def test_bfs_without_a_visited_pick_ticks_nothing() -> None:
    choice = {"graph": "grid", "queue": "todo", "visited": "", "distance": ""}
    views = _ready(run_debugger(PY_MAZE_BFS, choice={"algorithm": "bfs", "variables": choice}))
    assert views and not any(any(row) for view in views for row in view["visited"])
    assert all(isinstance(cell, str) for view in views for row in view["rows"] for cell in row)


def test_a_graph_ticks_the_picked_visited_array_under_any_name() -> None:
    code = PY_BFS.replace("dist", "zz")
    choice = {"graph": "graph", "queue": "q", "visited": "zz", "distance": ""}
    views = _ready(run_debugger(code, choice={"algorithm": "bfs", "variables": choice}))
    assert sorted(views[-1]["visited"]) == ["0", "1", "2", "3"]
    assert all(view["labels"] is None for view in views)


def test_current_slot_offers_integers_with_the_looped_vertex_first() -> None:
    slots, likely = ranked_candidates(CPP_DFS_X, "cpp")
    assert slots["current"][0] == "x"
    assert {"lt", "i", "n", "a", "b"} <= set(slots["current"])
    assert "main" not in slots["current"] and "v" not in slots["current"]
    assert likely["current"] == ["x"]


def test_python_bfs_offers_the_popped_vertex() -> None:
    code = "from collections import deque\ng=[[1],[0]]\nq=deque([0])\nwhile q:\n    u = q.popleft()\n    for v in g[u]:\n        pass\n"
    slots, likely = ranked_candidates(code, "python")
    assert "u" in slots["current"] and likely["current"][0] == "u"


def test_the_candidates_endpoint_lists_character_maps() -> None:
    code = "#include <bits/stdc++.h>\nchar s[5][5];\nint main(){int x=0; s[x][0]='#';}\n"
    response = TestClient(app).post("/api/candidates", json={"code": code, "language": "cpp"})
    assert response.json()["maps"] == ["s"]


PY_DFS_U = """g = [[1, 2], [0], [0]]
seen = [False] * 3


def dfs(u):
    seen[u] = True
    for w in g[u]:
        if not seen[w]:
            dfs(w)


dfs(0)
"""


def test_no_current_when_opted_out() -> None:
    result = run_debugger(PY_DFS_U, choice={"algorithm": "dfs", "variables": {"graph": "g", "current": ""}})
    assert all(s["visualization"].get("current") is None for s in result["steps"] if s.get("visualization"))


def test_python_picked_current_vertex_is_drawn() -> None:
    result = run_debugger(PY_DFS_U, choice={"algorithm": "dfs", "variables": {"graph": "g", "current": "u"}})
    currents = [s["visualization"].get("current") for s in result["steps"] if s["function"] == "dfs"]
    assert "0" in currents and "1" in currents


@requires_cpp
def test_picked_current_vertex_is_drawn() -> None:
    choice = {"algorithm": "dfs", "variables": {"graph": "v", "current": "x"}}
    result = run_debugger(CPP_DFS_X, language="cpp", stdin_text="4\n1 2\n4 2\n3 1\n", choice=choice)
    currents = [s["visualization"].get("current") for s in result["steps"] if s["function"] == "dfs"]
    assert currents[:2] == ["1", "1"] and "2" in currents and "4" in currents
    main_steps = [s for s in result["steps"] if s["function"] == "main" and s["line"] < 36]
    assert all(s["visualization"].get("current") is None for s in main_steps)


def test_a_looped_vertex_the_declarations_miss_is_still_offered() -> None:
    cpp = "int n;\nvector<int> g[10];\nvoid dfs(int u) {\n    for (int v : g[u]) dfs(v);\n}\nint main() { dfs(1); }\n"
    slots, likely = ranked_candidates(cpp, "cpp")
    assert likely["current"][0] == "u" and "u" in slots["current"]
    py = "from collections import deque\ng = [[1], []]\nq = deque([0])\nwhile q:\n    u, d = q.popleft()\n    for v in g[u]:\n        q.append((v, d + 1))\n"
    assert ranked_candidates(py, "python")[1]["current"][0] == "u"


def test_a_counting_loop_counter_is_not_the_default_vertex() -> None:
    py = "from collections import deque\ng = [[1], []]\nn = 2\nfor i in range(n):\n    for y in g[i]:\n        pass\nq = deque([0])\nwhile q:\n    u = q.popleft()\n    for v in g[u]:\n        q.append(v)\n"
    slots, likely = ranked_candidates(py, "python")
    assert likely["current"][0] == "u" and "i" not in likely["current"] and "i" in slots["current"]
    cpp = "int n;\nvector<int> g[10];\nvoid dfs(int u) {\n    for (int v : g[u]) dfs(v);\n}\nint main() {\n    for (int k = 1; k <= n; k++) for (int y : g[k]) n++;\n    dfs(1);\n}\n"
    likely = ranked_candidates(cpp, "cpp")[1]
    assert likely["current"][0] == "u" and "k" not in likely["current"]


PY_MERGE_SORT = """def merge_sort(a):
    if len(a) <= 1:
        return a
    mid = len(a) // 2
    left = merge_sort(a[:mid])
    right = merge_sort(a[mid:])
    result = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            result.append(left[i])
            i += 1
        else:
            result.append(right[j])
            j += 1
    result += left[i:]
    result += right[j:]
    return result


a = [5, 2, 4, 6, 1, 3]
print(*merge_sort(a))
"""


def test_a_local_of_another_call_is_never_marked_changed() -> None:
    # User report 2026-11-23: each call's own `a` never changes, but returning to the caller
    # compared its `a` with the callee's and marked [5] -> [5, 2, 4] New, [2, 4] -> [5, 2, 4] Changed.
    steps = run_debugger(PY_MERGE_SORT, choice={"algorithm": "sorting", "variables": {"array": "a"}})["steps"]
    views = [view for step in steps for view in (step["visualization"], step["views"]["array:a"]) if view.get("ready")]
    assert views and all(not view.get("written") and not view.get("added") for view in views)


def test_recursion_tree_labels_show_list_values() -> None:
    # User's choice 2026-11-23: `merge_sort([5,2,4])` and `→ [2,4,5]`, not `list[3]`.
    nodes = run_debugger(PY_MERGE_SORT, choice={"algorithm": "recursion", "variables": {}})["algorithm"]["recursion_tree"]["nodes"]
    assert nodes[1]["label"] == "merge_sort([5,2,4,6,1,3])" and nodes[1]["return_value"] == "[1,2,3,4,5,6]"
    assert nodes[2]["label"] == "merge_sort([5,2,4])" and nodes[2]["return_value"] == "[2,4,5]"


def test_sorting_a_merge_sort_draws_the_halves_and_the_merged_list() -> None:
    # User's choice 2026-11-23 (mockup merge-mock.png, option A): `a` never changes in a merge
    # sort that returns new lists, so Sorting draws left / right / result while they exist.
    result = run_debugger(PY_MERGE_SORT, choice={"algorithm": "sorting", "variables": {"array": "a"}})
    assert result["algorithm"]["auto_renderer"] == "merge"
    views = [step["visualization"] for step in result["steps"] if step["visualization"].get("ready")]
    rows = [[row["name"] for row in view["rows"]] for view in views]
    assert ["a"] in rows and ["left", "right", "result"] in rows
    top = [view for view in views if view.get("call") == "merge_sort([5,2,4,6,1,3])" and len(view["rows"]) == 3]
    assert any(view["rows"][2]["values"] == [1, 2, 3, 4, 5, 6] for view in top)
    # Entries below i / j went into result already; only a half's own index marks it.
    left = next(view["rows"][0] for view in top if view["rows"][0].get("done") == [0])
    assert left["done_into"] == "result" and [marker["label"] for marker in left["markers"]] == ["i"]
    assert all(marker["label"] != "mid" for view in top for row in view["rows"] for marker in row["markers"])
    assert [2] in [view["rows"][2].get("added") for view in top]
    # Back at module level the finished merge stays, not the unsorted input.
    final = result["steps"][-1]["visualization"]
    assert final.get("carried") and final["rows"][2]["values"] == [1, 2, 3, 4, 5, 6]


PY_ISLANDS = """grid = ["#.#", "#..", "..#"]
n, m = 3, 3
visited = [[False] * m for _ in range(n)]


def dfs(x, y):
    if x < 0 or y < 0 or x >= n or y >= m:
        return
    if grid[x][y] != '#' or visited[x][y]:
        return
    visited[x][y] = True
    dfs(x + 1, y)
    dfs(x, y + 1)


for i in range(n):
    for j in range(m):
        if grid[i][j] == '#' and not visited[i][j]:
            dfs(i, j)
"""


def test_land_marked_visited_is_not_a_wall() -> None:
    # `#` is the land counted here: the picked visited table ticks it, so it is not drawn as walls.
    result = run_debugger(PY_ISLANDS, choice={"algorithm": "dfs", "variables": {"graph": "grid", "visited": "visited"}})
    last = result["steps"][-1]["visualization"]
    assert last["walls"] == []
    assert last["visited"] == [[True, False, True], [True, False, False], [False, False, True]]


def test_a_pair_subscripting_two_tables_is_read_out_once() -> None:
    result = run_debugger(PY_ISLANDS, choice={"algorithm": "dfs", "variables": {"graph": "grid", "visited": "visited"}})
    readouts = [step["visualization"].get("coordinates") or [] for step in result["steps"]]
    assert any(readouts) and all(len(lines) == len(set(lines)) for lines in readouts)


def test_rows_cut_out_of_one_string_are_a_map() -> None:
    # The page's own example builds its maze this way. A substring or a row of numbers is no map.
    maze = 'chars = "".join(data)\nvis = [[False] * m]\na = [chars[i * m:(i + 1) * m] for i in range(n)]\n'
    assert slot_candidates(maze, "python")["graph"] == ["a", "vis"]
    assert character_maps(maze, "python") == ["a"]
    assert slot_candidates("s = input()\nparts = [s[i:i + 2] for i in range(3)]\n", "python")["graph"] == []
    assert slot_candidates("nums = [1, 2]\nrows = [nums[i * m:(i + 1) * m] for i in range(n)]\n", "python")["graph"] == []
