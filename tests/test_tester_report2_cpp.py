"""Fixes for the C++ problems in the tester's second report, 2026-12-25 (numbers are the report's)."""

import ast
import shutil

import pytest

from app.chooser import ranked_candidates, table_uses
from app import cpp_runner
from app.cpp_outline import cpp_outline
from app.cpp_source import analyze_source
from app.runner import run_debugger

requires_cpp = pytest.mark.skipif(
    not (shutil.which("g++") and shutil.which("gdb")),
    reason="g++ and gdb are required for C++ tracing tests",
)
HEAD = "#include <bits/stdc++.h>\nusing namespace std;\n"


def _run(code: str, algorithm: str, stdin: str = "", language: str = "cpp", **variables: str) -> dict:
    result = run_debugger(code, language=language, stdin_text=stdin, choice={"algorithm": algorithm, "variables": variables})
    assert result["status"] == "completed", result["error"]
    return result


def _drawn(code: str, algorithm: str, stdin: str = "", **variables: str) -> list[dict]:
    return [step["visualization"] for step in _run(code, algorithm, stdin, **variables)["steps"]]


def _edges(view: dict) -> set[str]:
    return {f"{edge['source']}-{edge['target']}" for edge in view["edges"]}


# The testers' toolchain, MSYS2's, cannot open a path with Chinese letters


def test_a_chinese_user_folder_is_not_worked_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cpp_runner.os, "name", "nt")
    monkeypatch.setenv("PUBLIC", "C:\\Users\\Public")
    for folder, used in (("C:\\Users\\amy\\Temp", None), ("C:\\Users\\王小明\\Temp", "C:\\Users\\Public")):
        monkeypatch.setattr(cpp_runner.tempfile, "gettempdir", lambda: folder)
        assert cpp_runner._work_folder() == used


def test_a_program_gdb_could_not_start_is_not_completed() -> None:
    status, error = cpp_runner._execution_status("", "trace.gdb:92: Error in sourced command file:\nError creating process program.exe (error 2)\n")
    assert status == "exception" and error["type"] == "DebuggerError"


@pytest.mark.parametrize("errors, error", [
    ("terminate called after throwing an instance of 'std::runtime_error'\n  what():  bad\n", {"type": "std::runtime_error", "message": "bad"}),
    ("Assertion failed: a == 2, file program.cpp, line 6\n", {"type": "AssertionFailed", "message": "assert(a == 2) failed."}),
    ("/c++/bits/stl_vector.h:1253: int& f(): Assertion '__n < this->size()' failed.\n", {"type": "std::out_of_range", "message": "Index out of range: __n < this->size() failed."}),
    ("", {"type": "Aborted", "message": "The program called abort()."}),
])
def test_an_abort_gdb_has_no_name_for_is_a_runtime_error(errors: str, error: dict) -> None:
    output = "\nThread 1 received signal ?, Unknown signal.\n0x00007ffa26b5527e in ucrtbase!abort ()\n"
    assert cpp_runner._execution_status(output, errors + "gdb: unknown target exception 0xc0000409 at 0x7ffa26b5527e\n") == ("exception", error)


# 17. An array handed to a function


def _bubble(parameter: str, name: str, declaration: str, call: str, before: str = "") -> str:
    return HEAD + f"""{before}
void bsort({parameter}, int n) {{
    for (int i = 0; i < n; i++)
        for (int j = 0; j + 1 < n - i; j++)
            if ({name}[j] > {name}[j + 1])
                swap({name}[j], {name}[j + 1]);
}}
int main() {{
    int n = 3;
    {declaration}
    bsort({call}, n);
    cout << 1;
}}
"""


@requires_cpp
@pytest.mark.parametrize("picked, code, start", [
    ("a", _bubble("int a[]", "a", "int a[3] = {3, 1, 2};", "a"), [3, 1, 2]),
    ("a", _bubble("int *a", "a", "int k = 3;\n    int a[k];\n    for (int i = 0; i < 3; i++)\n        a[i] = (i + 2) % 3 + 1;", "a"), [3, 1, 2]),
    ("a", _bubble("ll a[]", "a", "a[0] = 3, a[1] = 1, a[2] = 2;", "a", "#define ll long long\nll a[100005];"), [3, 1, 2]),
    # The same array under another name inside the function, whichever of the two was picked.
    ("nums", _bubble("int x[]", "x", "int nums[3] = {3, 1, 2};", "nums"), [3, 1, 2]),
    ("x", _bubble("int x[]", "x", "int nums[3] = {3, 1, 2};", "nums"), [3, 1, 2]),
])
def test_an_array_moves_while_a_function_sorts_it(picked: str, code: str, start: list[int]) -> None:
    steps = _run(code, "sorting", array=picked)["steps"]
    inside = [step["visualization"] for step in steps if step["function"] == "bsort"]
    assert not any(view.get("carried") for view in inside)
    shown = [tuple(view["values"]) for view in inside]
    assert shown[0] == tuple(start) and shown[-1] == tuple(sorted(start)) and len(set(shown)) == 3
    assert [0, 1] in [view.get("written") for view in inside]
    assert any(marker["label"] == "j" for view in inside for marker in view["markers"])
    assert "homes" not in steps[-1]
    if picked == "x":  # drawn from the first step the array has data, not from the call on
        assert next(step["function"] for step in steps if step["visualization"].get("ready")) == "main"


@requires_cpp
def test_merge_sort_with_pointers_keeps_the_array_in_view() -> None:
    code = HEAD + """void merge(int *a, int l, int m, int r) {
    int tmp[10], k = 0, i = l, j = m + 1;
    while (i <= m && j <= r) tmp[k++] = a[i] < a[j] ? a[i++] : a[j++];
    while (i <= m) tmp[k++] = a[i++];
    while (j <= r) tmp[k++] = a[j++];
    for (int t = 0; t < k; t++) a[l + t] = tmp[t];
}
void ms(int *a, int l, int r) {
    if (l >= r) return;
    int m = (l + r) / 2;
    ms(a, l, m);
    ms(a, m + 1, r);
    merge(a, l, m, r);
}
int main() {
    int a[] = {4, 3, 2, 1};
    ms(a, 0, 3);
    cout << a[0];
}
"""
    views = _drawn(code, "sorting", array="a")
    assert not any(view.get("carried") for view in views[1:])
    assert [3, 4, 2, 1] in [view["values"] for view in views] and views[-1]["values"] == [1, 2, 3, 4]


@requires_cpp
def test_a_pointer_is_read_to_the_end_of_the_array_it_points_into() -> None:
    code = HEAD + """int sum(int a[], int n) {
    int b[2] = {7, 8};
    int s = b[0];
    for (int i = 0; i < n; i++)
        s += a[i];
    return s;
}
int main() {
    int a[3] = {3, 1, 2}, c[2] = {9, 9};
    cout << sum(a, 3);
    cout << sum(c, 2);
    cout << sum(a + 1, 2);
    int *h = new int[2]{5, 6};
    cout << sum(h, 2);
}
"""
    steps = run_debugger(code, language="cpp")["steps"]
    seen = [step["locals"]["a"] for step in steps if step["function"] == "sum" and step["line"] == 8]
    assert [[item["value"] for item in value.get("items", [])] for value in seen[:3]] == [[3, 1, 2], [9, 9], [1, 2]]
    assert seen[3]["type"] == "object"  # memory from `new`: its length is not known


def test_a_pointer_to_one_value_is_no_array() -> None:
    code = HEAD + "void sw(int *a, int *b) {\n    int t = *a;\n    *a = *b;\n    *b = t;\n}\nvoid f(int *p, int *q, int n) {\n    p[0] = n;\n    sw(p, q);\n}\nvoid g(int *w, char *s) {\n    f(w, w, 1);\n}\n"
    specs = [(spec.name, spec.kind) for spec in analyze_source(code).vectors]
    assert specs == [("p", "array"), ("w", "array")]
    member = "struct S {\n    int a[5];\n    void f(int a[][4], char g[][9]) {\n        int b[3], c, d[2][2];\n    }\n};\n"
    assert [(spec.name, spec.kind) for spec in analyze_source(member).vectors] == [("a", "matrix"), ("g", "matrix"), ("b", "home"), ("d", "home")]


@requires_cpp
def test_a_function_and_a_lambda_on_one_line_do_not_end_the_trace() -> None:
    code = HEAD + "void show(int a[], int n) { for (int i = 0; i < n; i++) cout << a[i]; }\nint main() {\n    int a[3] = {3, 1, 2};\n    show(a, 3);\n    auto f = [&](int a[], int n) { return a[0] + n; };\n    cout << f(a, 3);\n}\n"
    assert _drawn(code, "array", array="a")[-1]["values"] == [3, 1, 2]


# 18. Pointers declared together


@requires_cpp
def test_prev_and_next_on_one_line_are_a_linked_list() -> None:
    code = HEAD + "struct Node { int val; Node *prev, *next; };\nint main() {\n    Node *head = new Node{0, nullptr, nullptr}, *tail = head;\n    int x;\n    while (cin >> x) {\n        tail->next = new Node{x, tail, nullptr};\n        tail = tail->next;\n    }\n    cout << 1;\n}\n"
    assert ranked_candidates(code, "cpp")[0]["node"] == ["head", "tail"]
    last = _drawn(code, "linked_list", "1 2 3", node="head")[-1]
    assert [[item["text"] for item in row["items"]] for row in last["rows"]] == [["0", "1", "2", "3"]]


@pytest.mark.parametrize("fields, found", [
    ("Node *prev = nullptr, *next = nullptr;", True), ("Node *child[2], *next;", True), ("Node *a{nullptr}, *b, *next{nullptr};", True),
    ("Node *prev; int next;", False), ("Node *prev; Other *x, *next;", False),
])
def test_which_structs_are_linked_list_nodes(fields: str, found: bool) -> None:
    assert (analyze_source(f"struct Node {{ int val; {fields} }};\n").node_types == {"Node"}) is found


# 19. Words


@requires_cpp
def test_words_of_different_lengths_are_one_cell_each() -> None:
    code = HEAD + "int main() {\n    int n;\n    cin >> n;\n    vector<string> a(n);\n    for (auto& s : a) cin >> s;\n    for (int i = 0; i < n; i++)\n        for (int j = i + 1; j < n; j++)\n            if (a[j] < a[i]) swap(a[i], a[j]);\n    cout << a[0];\n}\n"
    views = _drawn(code, "sorting", "3\npear fig apple\n", array="a")
    assert {view["renderer"] for view in views} == {"cells"}
    assert views[-1]["values"] == ['"apple"', '"fig"', '"pear"'] and not any(view.get("carried") for view in views)
    # Nothing picked: not a map frozen at its last even state either.
    assert _drawn(code, "other", "3\npear fig apple\n")[-1]["values"] == ['"apple"', '"fig"', '"pear"']
    assert _drawn(code, "sorting", "3\ncat bee ant\n", array="a")[-1]["rows"] == [list("ant"), list("bee"), list("cat")]


def test_python_words_added_one_by_one_are_cells_and_a_map_is_not() -> None:
    words = "a = []\nfor w in ['pear', 'fig', 'apple']:\n    a.append(w)\na.sort()\nx = 1\n"
    last = _run(words, "sorting", language="python", array="a")["steps"][-1]["visualization"]
    assert last["renderer"] == "cells" and last["values"] == ["'apple'", "'fig'", "'pear'"]
    board = "a = ['', '']\nfor r in range(2):\n    for c in 'x.#':\n        a[r] += c\nx = 1\n"
    assert _run(board, "array", language="python", array="a")["steps"][-1]["visualization"]["renderer"] == "grid"


# 20, 21. Labels of the recursion tree


@requires_cpp
def test_a_call_shows_what_its_containers_hold() -> None:
    code = HEAD + "int total(vector<int> v, string s, int w[]) {\n    if (v.empty()) return w[0];\n    int x = v.back();\n    v.pop_back();\n    return x + total(v, s, w);\n}\nint main() {\n    int w[2] = {5, 6};\n    cout << total({1, 2}, \"ab\", w);\n}\n"
    nodes = _run(code, "recursion")["algorithm"]["recursion_tree"]["nodes"]
    assert [node["label"] for node in nodes[1:]] == ['total([1,2],"ab",[5,6])', 'total([1],"ab",[5,6])', 'total([],"ab",[5,6])']


@requires_cpp
def test_a_member_function_does_not_show_this() -> None:
    code = HEAD + "struct S {\n    int calls = 0;\n    int fib(int n) { calls++; return n < 2 ? n : fib(n - 1) + fib(n - 2); }\n};\nint main() {\n    S s;\n    cout << s.fib(2);\n}\n"
    nodes = _run(code, "recursion")["algorithm"]["recursion_tree"]["nodes"]
    assert [(node["label"], node["title"], node["params"]) for node in nodes[1:]] == [
        ("fib(2)", "fib(n=2)", ["n"]), ("fib(1)", "fib(n=1)", ["n"]), ("fib(0)", "fib(n=0)", ["n"]),
    ]


# Mazes and adjacency matrices, as problems 1 and 2 in Python

MAZE = HEAD + """int main() {
    vector<vector<int>> g = {{0, 1, 0}, {0, 0, 0}, {1, 1, 0}};
    vector<vector<int>> vis(3, vector<int>(3));
    int dx[4] = {0, 1, 0, -1}, dy[4] = {1, 0, -1, 0};
    queue<pair<int, int>> q;
    q.push({0, 0});
    vis[0][0] = 1;
    while (!q.empty()) {
        FRONT
        q.pop();
        for (int k = 0; k < 4; k++) {
            int nx = x + dx[k], ny = y + dy[k];
            if (nx < 0 || ny < 0 || nx >= 3 || ny >= 3 || vis[nx][ny]) continue;
            if (COND) continue;
            vis[nx][ny] = 1;
            q.push({nx, ny});
        }
    }
}
"""


@requires_cpp
@pytest.mark.parametrize("front, condition", [
    ("auto [x, y] = q.front();", "g[nx][ny] == 1"),
    ("pair<int, int> p = q.front();\n        int x = p.first, y = p.second;", "g[nx][ny]"),
    ("int x = q.front().first, y = q.front().second;", "g[nx][ny] != 0"),
])
def test_a_cpp_maze_of_numbers_named_g_is_a_grid_with_walls(front: str, condition: str) -> None:
    code = MAZE.replace("FRONT", front).replace("COND", condition)
    for algorithm, variables in (("bfs", {"graph": "g", "queue": "q", "visited": "vis"}), ("other", {})):
        views = _drawn(code, algorithm, **variables)
        assert views[-1]["renderer"] == "grid" and {(cell["row"], cell["column"]) for cell in views[-1]["walls"]} == {(0, 1), (2, 0), (2, 1)}
        assert views[-1]["visited"] == [[True, False, True], [True, True, True], [False, False, True]]
        assert any("x,y = (1, 1)" in view.get("coordinates", []) for view in views)


@requires_cpp
def test_a_cpp_maze_passed_to_a_function_is_still_drawn() -> None:
    code = HEAD + "bool vis[3][3];\nvoid dfs(int m[][3], int r, int c) {\n    if (r < 0 || c < 0 || r > 2 || c > 2 || vis[r][c] || m[r][c] == 1)\n        return;\n    vis[r][c] = true;\n    dfs(m, r, c + 1);\n    dfs(m, r + 1, c);\n}\nint main() {\n    int g[3][3] = {{0, 1, 0}, {0, 0, 0}, {1, 1, 0}};\n    dfs(g, 0, 0);\n    cout << 1;\n}\n"
    steps = _run(code, "dfs", graph="m", visited="vis")["steps"]
    inside = [step["visualization"] for step in steps if step["function"] == "dfs"]
    assert not any(view.get("carried") for view in inside) and any(view.get("active") for view in inside)
    assert inside[5]["rows"] == [[0, 1, 0], [0, 0, 0], [1, 1, 0]] and len(inside[5]["walls"]) == 3


MATRIX = HEAD + """int adj[105][105], vis[105], n, m;
int main() {
    cin >> n >> m;
    for (int i = 0; i < m; i++) {
        int a, b;
        cin >> a >> b;
        adj[a][b] = adj[b][a] = 1;
    }
    queue<int> q;
    q.push(1);
    vis[1] = 1;
    while (!q.empty()) {
        int u = q.front();
        q.pop();
        for (int v = 1; v <= n; v++) {
            if (adj[u][v] && !vis[v]) {
                vis[v] = 1;
                q.push(v);
            }
        }
    }
}
"""


@requires_cpp
def test_a_cpp_adjacency_matrix_joins_only_its_ones() -> None:
    for algorithm, variables in (("bfs", {"graph": "adj", "queue": "q", "current": "u", "visited": "vis"}), ("other", {})):
        last = _drawn(MATRIX, algorithm, "5 3\n1 2\n2 3\n3 4\n", **variables)[-1]
        assert last["renderer"] == "graph" and last["nodes"] == ["1", "2", "3", "4", "5"]
        assert _edges(last) == {"1-2", "2-1", "2-3", "3-2", "3-4", "4-3"}


def test_table_uses_reads_cpp_like_python() -> None:
    assert table_uses(MATRIX, "cpp") == {"adj": "matrix"}
    assert table_uses(MAZE.replace("FRONT", "auto [x, y] = q.front();").replace("COND", "g[nx][ny] == 1"), "cpp") == {"vis": "table", "g": "table"}
    by_index = "void dfs(int u) {\n    for (int i = 0; i < (int)pal[u].size(); i++) {\n        int v = pal[u][i];\n        if (!vis[v]) dfs(v);\n    }\n}\n"
    assert table_uses(by_index, "cpp") == {"pal": "neighbours"}
    by_value = "auto go = [&](auto self, int u) -> void { for (auto v : pal[u]) self(self, v); };\n"
    assert table_uses(by_value, "cpp") == {"pal": "neighbours"}
    printed = "int main() { for (int i = 0; i < n; i++) for (int j = 0; j < t[i].size(); j++) printf(\"%d\", t[i][j]); }\n"
    assert table_uses(printed, "cpp") == {"t": "table"}


def test_the_outline_keeps_the_shape_of_the_program() -> None:
    code = "struct S { int c = 0; S(int x) : c(x) {} };\nint f(int a[], const string &s) {\n    if (a[0] && !s.empty()) return 1; else if (a[1]) { a[1]--; } else return -1;\n    do { a[0]++; } while (a[0] < 3);\n    int b[] = {1, 2}, c(3);\n    vis[b[0]] = true, q.push({1, 2});\n    sort(b, b + 2, [](int x, int y) { return x > y; });\n    while (cin >> c) continue;\n}\n"
    assert ast.unparse(cpp_outline(code)).split("\n\n")[-1] == """def f(a, s):
    if a[0] and (not s.empty()):
        return 1
    elif a[1]:
        a[1] -= 1
    else:
        return -1
    while unknown:
        a[0] += 1
    b = (1, 2)
    c = 3
    vis[b[0]] = True
    q.push((1, 2))
    pass
    while cin >> c:
        continue"""
    for broken in ("int main() {", "}}}", "for (;;", "int main() { if (x { } }", "#define A(x) x\nA({)", ""):
        assert isinstance(cpp_outline(broken), ast.Module)
