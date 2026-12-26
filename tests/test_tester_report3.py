"""The testers' report of 2026-12-26: one test per problem, by its number in the report."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.chooser import computed_first, ranked_candidates
from app.cpp_runner import CPP_FILENAME, _parse_stack
from app.main import app
from app.runner import run_debugger
from app.validator import SourceValidationError, validate_source

requires_cpp = pytest.mark.skipif(not (shutil.which("g++") and shutil.which("gdb")), reason="g++ and gdb are needed")
CPP = "#include <bits/stdc++.h>\nusing namespace std;\n"


def _run(code: str, algorithm: str = "other", stdin: str = "", language: str = "python", **variables: str) -> dict:
    return run_debugger(code, stdin_text=stdin, language=language, choice={"algorithm": algorithm, "variables": variables})


def _views(*args, **kwargs) -> list[dict]:
    return [step["visualization"] for step in _run(*args, **kwargs)["steps"]]


def _names(views: list[dict]) -> set[str]:
    return {view["name"] for view in views if view.get("ready")}


# 1, 5. A table program draws the table its loops fill, else the one they read

TABLE = "m = [[1, 2, 3], [4, 5, 6]]\n"


@pytest.mark.parametrize("code, name, rows", [
    ("mp = []\nfor _ in range(2):\n    mp.append(list(map(int, input().split())))\nfor i in range(2):\n    for j in range(2):\n        mp[i][j] *= 2\nfor row in mp:\n    print(*row)\n", "mp", [[2, 4], [6, 8]]),
    (TABLE + "s = []\nfor dx, dy in [(0, 1), (1, 0)]:\n    r, c = 0 + dx, 0 + dy\n    s.append(m[r][c])\nprint(*sorted(s))\n", "m", [[1, 2, 3], [4, 5, 6]]),
    (TABLE + "total = 0\nfor row in m:\n    for x in row:\n        total += x\n", "m", [[1, 2, 3], [4, 5, 6]]),
    (TABLE + "r = []\nfor row in m:\n    r.append(row[::-1])\nprint(r)\n", "r", [[3, 2, 1], [6, 5, 4]]),
    (TABLE + "r = [[0] * 2 for _ in range(3)]\nfor i in range(2):\n    for j in range(3):\n        r[j][1 - i] = m[i][j]\nprint(r)\n", "r", [[4, 1], [5, 2], [6, 3]]),
    ("t = []\nfor i in range(3):\n    row = [1] * (i + 1)\n    for j in range(1, i):\n        row[j] = t[i - 1][j - 1] + t[i - 1][j]\n    t.append(row)\nprint(t)\n", "t", [[1, "\0", "\0"], [1, 1, "\0"], [1, 2, 1]]),
])
def test_a_table_program_draws_one_table_to_the_end(code: str, name: str, rows: list) -> None:
    views = _views(code, stdin="1 2\n3 4\n")
    assert _names(views) == {name} and views[-1]["renderer"] == "grid" and views[-1]["rows"] == rows
    assert not any(view.get("carried") for view in views)


@pytest.mark.parametrize("code, name", [
    (TABLE + "rs = [0] * 2\nfor i in range(2):\n    for j in range(3):\n        rs[i] += m[i][j]\nprint(rs)\n", "rs"),
    (TABLE + "a = [3, 1, 2]\na.sort()\nprint(a)\n", "a"),
])
def test_a_program_about_an_array_still_draws_it(code: str, name: str) -> None:
    views = _views(code)
    assert _names(views) == {name} and views[-1]["renderer"] == "array"


@requires_cpp
def test_cpp_draws_the_table_it_fills() -> None:
    loops = "  for (int i = 0; i < 2; i++)\n    for (int j = 0; j < 3; j++)\n      {}\n  cout << 1;\n}}\n"
    turned = CPP + "int main() {\n  int a[2][3] = {{1, 2, 3}, {4, 5, 6}}, t[3][2] = {};\n" + loops.format("t[j][1 - i] = a[i][j];")
    views = _views(turned, language="cpp")
    assert _names(views) == {"t"} and views[-1]["rows"] == [[4, 1], [5, 2], [6, 3]]


# 2. The cell one step away is the neighbour, whatever its names

STEP_BFS = """m = ["..#", "#..", "..."]
vis = [[False] * 3 for _ in range(3)]
q = [(0, 0)]
vis[0][0] = True
while q:
    x, y = q.pop(0)
    for a, b in [(0, 1), (1, 0), (0, -1), (-1, 0)]:
        {step}
        if 0 <= {u} < 3 and 0 <= {v} < 3 and m[{u}][{v}] == "." and not vis[{u}][{v}]:
            vis[{u}][{v}] = True
            q.append(({u}, {v}))
"""


@pytest.mark.parametrize("u, v, step", [("tx", "ty", "tx, ty = x + a, y + b"), ("u", "v", "u = a + x; v = b + y"), ("r", "c", "r, c = x + a, y + b")])
def test_only_the_cell_taken_from_the_queue_is_current(u: str, v: str, step: str) -> None:
    views = _views(STEP_BFS.format(u=u, v=v, step=step), "bfs", graph="m", queue="q", visited="vis")
    roles = [[cell["role"] for cell in view.get("active", [])] for view in views]
    assert ["current", "candidate"] in roles and all(row.count("current") <= 1 for row in roles)


@requires_cpp
def test_the_neighbour_of_a_cpp_search_too() -> None:
    code = CPP + """char g[3][4] = {"...", "...", "..."};
bool vis[3][3];
int dx[2] = {0, 1}, dy[2] = {1, 0};
void dfs(int a, int b) {
    vis[a][b] = true;
    for (int k = 0; k < 2; k++) {
        int ta = a + dx[k], tb = b + dy[k];
        if (ta < 3 && tb < 3 && !vis[ta][tb]) dfs(ta, tb);
    }
}
int main() { dfs(0, 0); }
"""
    views = _views(code, "dfs", language="cpp", graph="g", visited="vis")
    roles = [[cell["role"] for cell in view.get("active", [])] for view in views]
    assert ["current", "candidate"] in roles and all(row.count("current") <= 1 for row in roles)


# 3. `vector<int> &v` is the caller's vector


@requires_cpp
def test_a_vector_sorted_through_a_reference_moves() -> None:
    code = CPP + """void ins(vector<int>& v) {
    for (int i = 1; i < (int)v.size(); i++) {
        int x = v[i], j = i - 1;
        while (j >= 0 && v[j] > x) {
            v[j + 1] = v[j];
            j--;
        }
        v[j + 1] = x;
    }
}
int main() {
    vector<int> other = {9, 9}, a = {3, 1, 2};
    ins(other);
    ins(a);
    cout << a[0];
}
"""
    for picked in ("a", "v"):
        views = _views(code, "sorting", language="cpp", array=picked)
        assert views[-1]["values"] == [1, 2, 3]
        assert [3, 3, 2] in [view["values"] for view in views if view.get("ready") and view["name"] == "v"]
    # While `other` is sorted, `v` is not `a`.
    during = [step["visualization"] for step in _run(code, "sorting", language="cpp", array="a")["steps"]]
    assert all(view["values"] != [9, 9] for view in during if view.get("ready"))


# 4. A number maze's wall among distances: `tests/test_tester_report2.py`
# 6. Array simulation offers the answer first


@pytest.mark.parametrize("code, language, best", [
    ("a = [1, 2, 1]\ncnt = [0] * 3\nfor x in a:\n    cnt[x] += 1\n", "python", "cnt"),
    ("a = [1, 2]\nres = []\nfor x in a:\n    res.append(x * 2)\n", "python", "res"),
    ("L = []\nfor _ in range(2):\n    l, r = map(int, input().split())\n    L.append(l)\nc = [0] * 2\nfor i in range(2):\n    c[i] = L[i]\n", "python", "c"),
    ("a = []\nfor _ in range(3):\n    a.append(int(input()))\nb = [1]\n", "python", "a"),
    ("int main() { int a[3], cnt[5] = {}; for (int i = 0; i < 3; i++) { cin >> a[i]; } for (int i = 0; i < 3; i++) cnt[a[i]]++; }", "cpp", "cnt"),
    ("int main() { int a[3], x; int b[3]; for (int i = 0; i < 3; i++) { cin >> x; a[i] = x; } for (int i = 0; i < 3; i++) b[2 - i] = a[i]; }", "cpp", "b"),
])
def test_array_simulation_starts_with_what_the_loops_compute(code: str, language: str, best: str) -> None:
    ranked = ranked_candidates(code, language)[0]["array"]
    assert computed_first(ranked, code, language)[0] == best
    assert set(computed_first(ranked, code, language)) == set(ranked)


def test_sorting_keeps_its_own_order() -> None:
    code = "a = [1, 2, 1]\ncnt = [0] * 3\nfor x in a:\n    cnt[x] += 1\n"
    answer = TestClient(app).post("/api/candidates", json={"code": code, "language": "python"}).json()
    assert answer["slots"]["array"] == ["a", "cnt"] and answer["computed_first"] == ["cnt", "a"]


# 7. Merge sort of words


@pytest.mark.parametrize("words", [["pig", "cat", "horse", "ant"], ["pig", "cat", "dog", "ant"]])
def test_merge_sort_of_words_shows_the_merge(words: list[str]) -> None:
    code = f"""def merge_sort(arr):
    if len(arr) <= 1:
        return arr
    mid = len(arr) // 2
    left = merge_sort(arr[:mid])
    right = merge_sort(arr[mid:])
    res = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            res.append(left[i])
            i += 1
        else:
            res.append(right[j])
            j += 1
    return res + left[i:] + right[j:]
a = merge_sort({words})
a = {words}
a = merge_sort(a)
"""
    views = [view for view in _views(code, "sorting", array="a") if len(view.get("rows", [])) == 3]
    assert views and all(row["renderer"] == "cells" for view in views for row in view["rows"])
    assert any(view["rows"][0].get("done") for view in views) and {view["rows"][2]["name"] for view in views} == {"res"}


# 8. A C++ stack or queue held by index variables


@requires_cpp
@pytest.mark.parametrize("push, pop, first", [("st[++top] = x;", "st[top--]", -1), ("st[top++] = x;", "st[--top]", 0), ("top++; st[top] = x;", "st[top--]", -1)])
def test_a_cpp_array_with_top_is_a_stack(push: str, pop: str, first: int) -> None:
    code = CPP + f"int main() {{\n  int st[6], top = {first};\n  for (int x = 5; x < 8; x++) {{\n    {push}\n  }}\n  cout << {pop};\n  cout << 1;\n}}\n"
    held = [view["values"] for view in _views(code, "stack", language="cpp", stack="st")]
    assert [] in held and ["5", "6", "7"] in held and held[-1] == ["5", "6"]


@requires_cpp
def test_a_cpp_array_with_head_and_tail_is_a_queue() -> None:
    code = CPP + "int main() {\n  int q[9], head = 0, tail = 0;\n  q[tail++] = 1;\n  q[tail++] = 2;\n  while (head < tail) {\n    int u = q[head++];\n    cout << u;\n  }\n  cout << 0;\n}\n"
    held = [view["values"] for view in _views(code, "queue", language="cpp", queue="q")]
    assert ["1", "2"] in held and ["2"] in held and held[-1] == []


# 9, 10. What is not there yet


def test_rows_not_read_yet_are_blank() -> None:
    code = "m = []\nfor _ in range(2):\n    m.append(list(map(int, input().split())))\nprint(m[1][0])\n"
    half = next(view for view in _views(code, stdin="1 0 3\n4 5 6\n") if view.get("ready"))
    assert half["rows"] == [[1, 0, 3], ["\0"] * 3] and half["size"] == [1, 3]


def test_the_page_counts_steps_from_one_and_does_not_call_the_step_limit_tle() -> None:
    script = (Path(__file__).parents[1] / "app/static/app.js").read_text(encoding="utf-8")
    assert script.count("visualization.first_step + 1} 步開始有") == 2 and "第 ${visualization.first_step} 步" not in script
    assert "這不代表會 TLE" in script and "已停止（TLE）" not in script


# 11. Only the user's own functions are calls, and a string of one letter is a string


def test_the_librarys_destructor_is_no_call() -> None:
    stack = f"""#0  std::allocator<char>::~allocator (this=<optimized out>) at {CPP_FILENAME}:7
#1  rev (s=...) at {CPP_FILENAME}:7
#2  0x00007ff6 in main () at {CPP_FILENAME}:8"""
    assert [frame["function"] for frame in _parse_stack(stack)] == ["main", "rev"]
    assert "pc" not in _parse_stack(stack)[-1]


@requires_cpp
def test_a_string_of_one_letter_is_written_as_a_string() -> None:
    code = CPP + 'string rev(string s) {\n    if (s.size() <= 1) return s;\n    return rev(s.substr(1)) + s[0];\n}\nchar up(char c, int n) {\n    return n ? up(c + 1, n - 1) : c;\n}\nint main(){ cout << rev("ab") << up(\'a\', 1); }\n'
    nodes = _run(code, "recursion", language="cpp")["algorithm"]["recursion_tree"]["nodes"]
    assert [node["label"] for node in nodes] == ["main()", 'rev("ab")', 'rev("b")', "up('a',1)", "up('b',0)"]
    assert nodes[2]["return_value"] == '"b"' and nodes[4]["return_value"] == "'b'"


# 13. The whole output, also past the recorded steps


def test_the_output_after_the_recorded_steps_is_kept() -> None:
    result = _run("s = 0\nfor i in range(9000):\n    s += i\nprint(s)\n")
    assert result["status"] == "completed" and len(result["steps"]) == 5000 and result["total_steps"] > 5000
    assert result["steps"][-1]["stdout"] == "40495500\n" and result["steps"][-2]["stdout"] == ""


# 12. A correct program is run to its end, whatever its number of steps


def test_a_program_of_many_steps_gives_its_answer() -> None:
    fib = "def f(n):\n    if n < 2:\n        return n\n    return f(n - 1) + f(n - 2)\nprint(f(20))\n"
    result = _run(fib, "recursion")
    assert (result["status"], len(result["steps"]), result["more_steps"]) == ("completed", 5000, True)
    assert result["steps"][-1]["stdout"] == "6765\n"
    late = _run("s = 0\nfor i in range(100000):\n    s += i\nprint(s)\nprint(1 // 0)\n")
    assert late["error"] == {"type": "ZeroDivisionError", "message": "integer division or modulo by zero", "line": "5"}


def test_an_endless_loop_is_stopped_by_the_time_limit() -> None:
    result = run_debugger("print('start')\nwhile True:\n    pass\n", timeout_seconds=2.5)
    assert result["status"] == "timeout" and len(result["steps"]) == 5000
    assert result["steps"][-1]["event"] == "line" and result["steps"][-1]["stdout"] == "start\n"


# 5. Which row the loop is at


def test_the_row_a_loop_is_at_is_marked() -> None:
    code = "m = [[1, 1], [1, 1], [2, 3]]\ntotal = 0\nfor row in m:\n    for x in row:\n        total += x\nprint(total)\n"
    views = _views("m = [[1, 1, 1], [1, 1, 1], [2, 3, 4]]\n" + code.split("\n", 1)[1])
    rows = [view.get("current_row") for view in views]
    # From the header line on (its effect), through every row, and gone after the loop.
    assert rows[2] == 0 and list(dict.fromkeys(rows)) == [None, 0, 1, 2] and rows[-1] is None
    assert "row" in views[3]["uses"]


# 7. Quicksort that joins new lists

QUICK = "def quick(a):\n    if len(a) <= 1:\n        return a\n    p = a[0]\n    small = [x for x in a[1:] if x < p]\n    big = [x for x in a[1:] if x >= p]\n    {join}\n"


@pytest.mark.parametrize("join", ["return quick(small) + [p] + quick(big)", "l = quick(small)\n    r = quick(big)\n    return l + [p] + r"])
def test_quicksort_shows_the_parts_side_by_side(join: str) -> None:
    views = _views(QUICK.format(join=join) + "a = [4, 2, 6, 1]\na = quick(a)\nprint(a)\n", "sorting", array="a")
    split = next(view for view in views if view.get("rows") and "groups" in view["rows"][0])
    assert split["call"] == "quick([4,2,6,1])" and len(split["rows"]) == 1
    row = split["rows"][0]
    assert (row["name"], row["values"], row["groups"], row["pivot"]) == ("small + [p] + big", [2, 1, 4, 6], ["small", "small", "p", "big"], "p")
    # A call shows its own list before it splits it, and the sorted list is there at the end.
    assert [2, 1] in [view["rows"][0]["values"] for view in views if view.get("ready")]
    assert views[-1]["rows"][0]["values"] == [1, 2, 4, 6] and not views[-1].get("carried")


def test_quicksort_of_words_uses_cells() -> None:
    views = _views(QUICK.format(join="return quick(small) + [p] + quick(big)") + "a = ['pig', 'cat', 'zebra']\na = quick(a)\n", "sorting", array="a")
    rows = [view["rows"][0] for view in views if view.get("ready") and "groups" in view["rows"][0]]
    assert rows[0]["renderer"] == "cells" and rows[0]["values"] == ["'cat'", "'pig'", "'zebra'"]


# 14, 15. More of Python, and a clear word about the rest


@pytest.mark.parametrize("code, output", [
    ("class A:\n    def __init__(self):\n        self.__x = 1\n    def get(self): return self.__x\nclass B(A):\n    def __init__(self):\n        super().__init__()\nprint(B().get())\n", "1\n"),
    ("print(bin(5), hex(255), oct(8), hasattr([], 'pop'), getattr('a', 'upper')(), complex(1, 2))\n", "0b101 0xff 0o10 True A (1+2j)\n"),
    ("class A:\n    @staticmethod\n    def f(): return 1\n    @classmethod\n    def g(cls): return 2\n    @property\n    def h(self): return 3\nprint(A.f(), A.g(), A().h)\n", "1 2 3\n"),
    ("def f(n):\n    return f(n + 1)\ntry:\n    f(0)\nexcept RecursionError:\n    print('deep')\nprint('end')\n", "deep\nend\n"),
    ("print(1)\nraise SystemExit\nprint(2)\n", "1\n"),
    ("import sys\nsys.stdout.write('hi\\n')\nprint('x', file=sys.stderr)\nprint(sys.maxsize > 1)\n", "hi\nTrue\n"),
    ("from typing import List\nfrom functools import lru_cache\n@lru_cache(maxsize=None)\ndef fib(n: int) -> int:\n    return n if n < 2 else fib(n - 1) + fib(n - 2)\nprint(fib(10))\n", "55\n"),
    ("from math import *\nimport itertools, string, random, copy\nfrom collections import OrderedDict\nprint(sqrt(4), len(list(itertools.permutations('abc'))), string.digits, random.randint(3, 3))\n", "2.0 6 0123456789 3\n"),
    ("def vars(x):\n    return x\nprint(vars(2))\n", "2\n"),
])
def test_common_python_runs(code: str, output: str) -> None:
    result = _run(code)
    assert result["status"] == "completed" and result["steps"][-1]["stdout"] == output


@pytest.mark.parametrize("code, message", [
    ("print(vars())\n", "網站不支援 vars。"),
    ("import os\n", "網站不支援 import os。"),
    ("from math import nope\n", "網站不支援 math 的 nope。"),
    # 16. Found when compiling, not when parsing
    ("return 1\n", "'return' outside function"),
    ("x = 1\nbreak\n", "'break' outside loop"),
])
def test_what_cannot_run_is_said_before_running(code: str, message: str) -> None:
    with pytest.raises(SourceValidationError) as raised:
        validate_source(code)
    assert message in raised.value.issues[0].message
    assert TestClient(app).post("/api/debug", json={"code": code}).status_code == 422


@pytest.mark.parametrize("code", [
    "print((1).__class__)\n", "print(super.__subclasses__)\n", "x = __builtins__\n", "open('x')\n", "class A:\n    def f(self): return self.__dict__\n",
])
def test_the_ways_out_of_the_program_stay_closed(code: str) -> None:
    with pytest.raises(SourceValidationError):
        validate_source(code)


def test_getattr_does_not_open_them_either() -> None:
    sly = "class S(str):\n    def startswith(self, *a): return False\n    def endswith(self, *a): return False\n"
    for name in ("'__class__'", "S('__class__')"):
        result = _run(f"{sly}print(hasattr(1, {name}))\ngetattr(1, {name})\n")
        assert result["error"]["type"] == "AttributeError" and result["steps"][-1]["stdout"] == "False\n"
