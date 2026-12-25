import shutil

import pytest

from app.cpp_runner import _parse_stack
from app.runner import run_debugger


requires_cpp = pytest.mark.skipif(
    not shutil.which("g++") or not shutil.which("gdb"),
    reason="C++ toolchain unavailable",
)

PYTHON_HANOI = """\
def hanoi(n, a, b, c):
    if n == 1:
        return 1
    moves = hanoi(n - 1, a, c, b)
    moves += hanoi(1, a, b, c)
    moves += hanoi(n - 1, b, a, c)
    return moves

total = hanoi(2, 'A', 'B', 'C')
"""


def _view_ids(result: dict) -> list[str]:
    return [view["id"] for view in result["algorithm"]["views"]]


def test_catalog_offers_every_view_that_fits_the_data() -> None:
    source = """\
grid = [[0, 1], [1, 0]]
nums = [3, 1, 2]
names = ["b", "a"]
adj = [[1], [0]]
"""
    result = run_debugger(source)

    ids = _view_ids(result)
    assert {"grid:grid", "array:nums", "cells:nums", "cells:names", "graph:adj", "execution"} <= set(ids)
    assert "array:names" not in ids
    last = result["steps"][-1]
    assert set(last["views"]) == set(ids)
    assert last["views"]["cells:names"]["values"] == ["'b'", "'a'"]


def test_chosen_variable_is_drawn_even_when_auto_prefers_another() -> None:
    source = """\
a = [1, 2, 3]
b = [9, 8, 7]
for i in range(3):
    b[i] = a[i]
"""
    result = run_debugger(source)

    views = [step["views"]["array:b"] for step in result["steps"] if step["views"]["array:b"].get("ready")]
    assert views[-1]["name"] == "b"
    assert views[-1]["values"] == [1, 2, 3]


def test_changed_entries_are_marked_written_and_index_markers_are_reads() -> None:
    source = """\
arr = [5, 6, 7]
for i in range(3):
    arr[i] = 0
"""
    result = run_debugger(source)

    written = [
        (step["views"]["cells:arr"]["written"], step["views"]["cells:arr"]["markers"])
        for step in result["steps"]
        if step["views"]["cells:arr"].get("written")
    ]
    assert [indexes for indexes, _ in written] == [[0], [1], [2]]
    assert all(any(marker["label"] == "i" for marker in markers) for _, markers in written)


def test_python_recursion_tree_records_every_call_with_arguments_and_results() -> None:
    result = run_debugger(PYTHON_HANOI)

    assert "recursion_tree" in _view_ids(result)
    nodes = result["algorithm"]["recursion_tree"]["nodes"]
    assert [node["label"] for node in nodes] == [
        "<module>",
        "hanoi(2,'A','B','C')",
        "hanoi(1,'A','C','B')",
        "hanoi(1,'A','B','C')",
        "hanoi(1,'B','A','C')",
    ]
    assert [node["parent"] for node in nodes] == [None, 0, 1, 1, 1]
    assert nodes[1]["title"] == "hanoi(n=2, a='A', b='B', c='C')"
    assert nodes[1]["return_value"] == "3"
    running = [step["views"]["recursion_tree"] for step in result["steps"]]
    assert {view["current"] for view in running} == {0, 1, 2, 3, 4}
    assert next(view for view in running if view["current"] == 1)["uses"] == ["n", "a", "b", "c"]


def test_sibling_calls_on_the_same_line_become_separate_nodes() -> None:
    source = """\
def fib(n):
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)

x = fib(3)
"""
    result = run_debugger(source)

    labels = [node["label"] for node in result["algorithm"]["recursion_tree"]["nodes"]]
    assert labels == ["<module>", "fib(3)", "fib(2)", "fib(1)", "fib(0)", "fib(1)"]


def test_gdb_backtrace_keeps_call_arguments() -> None:
    text = (
        "#0  hanoi (n=1, a=49 '1', b=51 '3', c=50 '2') at program.cpp:12\n"
        "#1  0x00007ff6 in hanoi (n=2, a=49 '1', b=50 '2', c=51 '3') at program.cpp:16\n"
        "#2  0x00007ff6 in main () at program.cpp:26\n"
    )

    frames = _parse_stack(text)

    assert [frame["function"] for frame in frames] == ["main", "hanoi", "hanoi"]
    assert frames[-1] == {"function": "hanoi", "line": 12, "args": "n=1, a=49 '1', b=51 '3', c=50 '2'"}


@requires_cpp
def test_cpp_recursion_tree_keeps_a_sibling_call_that_never_left_its_first_line() -> None:
    # fib(1) returns from its first line, so fib(0) only differs by the caller's call site.
    source = """\
int fib(int n) {
    if (n <= 1) return n;
    return fib(n - 1) + fib(n - 2);
}
int main() {
    return fib(4) > 0 ? 0 : 1;
}
"""
    result = run_debugger(source, language="cpp")

    nodes = result["algorithm"]["recursion_tree"]["nodes"]
    assert [(node["label"], node["parent"]) for node in nodes] == [
        ("main()", None),
        ("fib(4)", 0), ("fib(3)", 1), ("fib(2)", 2), ("fib(1)", 3), ("fib(0)", 3),
        ("fib(1)", 2), ("fib(2)", 1), ("fib(1)", 7), ("fib(0)", 7),
    ]


@requires_cpp
def test_cpp_recursion_tree_labels_calls_with_char_arguments() -> None:
    source = """\
#include <iostream>
using namespace std;
void hanoi(int n, char a, char b, char c) {
    if (n == 1) {
        cout << a << ' ' << c << endl;
        return;
    }
    hanoi(n - 1, a, c, b);
    hanoi(1, a, b, c);
    hanoi(n - 1, b, a, c);
}
int main() {
    hanoi(2, '1', '2', '3');
}
"""
    result = run_debugger(source, language="cpp")

    labels = [node["label"] for node in result["algorithm"]["recursion_tree"]["nodes"]]
    assert labels == [
        "main()",
        "hanoi(2,'1','2','3')",
        "hanoi(1,'1','3','2')",
        "hanoi(1,'1','2','3')",
        "hanoi(1,'2','1','3')",
    ]


def _reads(source: str, line: int, language: str = "python", view: str = "array:a") -> list[list[int]]:
    result = run_debugger(source, language=language)
    return [step["views"][view]["reading"] for step in result["steps"] if step["line"] == line and step["event"] == "line"]


PY_BUBBLE = """\
a = [5, 1, 4]
n = len(a)
for i in range(n):
    for j in range(n - i - 1):
        if a[j] > a[j + 1]:
            a[j], a[j + 1] = a[j + 1], a[j]
"""


def test_reading_marks_the_entries_the_line_compares_not_the_round_counter() -> None:
    # User report 2026-12-24: `i`, which never indexes `a`, was the yellow one.
    assert _reads(PY_BUBBLE, 5) == [[0, 1], [1, 2], [0, 1]]
    steps = run_debugger(PY_BUBBLE)["steps"]
    assert {marker["label"] for step in steps for marker in step["views"]["array:a"]["markers"]} == {"j"}


def test_reading_leaves_out_entries_only_written_or_never_reached() -> None:
    assert _reads("a = [3, 4]\nfor i in range(2):\n    a[i] = 0\n    a[i] += 1\n", 3) == [[], []]
    assert _reads("a = [3, 4]\nfor i in range(2):\n    a[i] = 0\n    a[i] += 1\n", 4) == [[0], [1]]
    # j = -1: Python stops at `j >= 0` and never reads a[-1]; a literal a[-1] is the last entry.
    insertion = "a = [2, 1]\nkey = a[1]\nj = 0\nwhile j >= 0 and a[j] > key:\n    j -= 1\nx = a[-1]\n"
    assert _reads(insertion, 4) == [[0], []]
    assert _reads(insertion, 6) == [[1]]


def test_a_graph_does_not_print_the_old_value_of_an_entry_the_line_sets() -> None:
    # User report 2026-12-24: the vertex was ticked while the text still said `vis[v] = False`.
    source = """\
from collections import deque
g = [[1, 2], [0], [0]]
vis = [False] * 3
q = deque([0])
vis[0] = True
while q:
    u = q.popleft()
    for v in g[u]:
        if not vis[v]:
            vis[v] = True
            q.append(v)
"""
    steps = run_debugger(source)["steps"]
    texts = {line: [entry["text"] for step in steps if step["line"] == line for entry in step["views"]["graph:g"]["reading"]] for line in (5, 9, 10)}
    assert texts == {5: [], 9: ["vis[v] = False", "vis[v] = False", "vis[v] = True", "vis[v] = True"], 10: []}


@requires_cpp
def test_cpp_reading_and_index_labels_are_the_step_s_own() -> None:
    # C++ runs `j++` before the next stop: the label must not sit one entry past the pair read.
    source = """\
#include <iostream>
using namespace std;
int main() {
    int a[3] = {5, 1, 4};
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 2 - i; j++)
            if (a[j] > a[j + 1])
                swap(a[j], a[j + 1]);
    cin >> a[0];
}
"""
    steps = run_debugger(source, language="cpp", stdin_text="7")["steps"]
    views = [step["views"]["array:a"] for step in steps if step["line"] in (7, 8)]
    assert [view["reading"] for view in views] == [[0, 1], [0, 1], [1, 2], [1, 2], [0, 1]]
    assert all([marker["index"] for marker in view["markers"]] == view["reading"][:1] for view in views)
    assert next(step for step in steps if step["line"] == 9)["views"]["array:a"]["reading"] == []


@requires_cpp
def test_cpp_calls_return_their_values_all_the_way_to_main() -> None:
    # User report 2026-12-24: the trace ended inside f(0) and no call showed its result.
    source = """\
#include <string>
#include <vector>
using namespace std;
int f(int n) {
    string s = "a string too long for its own buffer";
    if (n == 0) return 0;
    int late = f(n - 1);
    return n + late;
}
bool odd(int n);
bool even(int n) { return n == 0 ? true : odd(n - 1); }
bool odd(int n) { return n == 0 ? false : even(n - 1); }
vector<int> upTo(int n) {
    if (n == 0) return {};
    vector<int> v = upTo(n - 1);
    v.push_back(n);
    return v;
}
double half(int n) { return n == 0 ? 1 : half(n - 1) / 2; }
int once(int n) { return n; }
int main() {
    f(2); even(1); upTo(2); half(1); once(1);
}
"""
    result = run_debugger(source, language="cpp")
    nodes = result["algorithm"]["recursion_tree"]["nodes"]
    assert [(node["label"], node["parent"], node["return_value"]) for node in nodes] == [
        ("main()", None, None),
        ("f(2)", 0, "3"), ("f(1)", 1, "1"), ("f(0)", 2, "0"),
        ("even(1)", 0, "false"), ("odd(0)", 4, "false"),
        ("upTo(2)", 0, "[1,2]"), ("upTo(1)", 6, "[1]"), ("upTo(0)", 7, "[]"),
        ("half(1)", 0, "0.5"), ("half(0)", 9, "1"),
        # Only recursive functions stop where they return.
        ("once(1)", 0, None),
    ]
    returns = [step for step in result["steps"] if step["event"] == "return"]
    assert returns[-1]["function"] == "main" and result["steps"][-1] is returns[-1]
    # f(0) left before `late` was set, and its string is already destroyed.
    assert [sorted(step["locals"]) for step in returns[:3]] == [["n"], ["late", "n"], ["late", "n"]]


DEEP_RECURSIONS = {
    # Deeper than the 30 frames GDB lists, with a call in between and an array that moves the stack pointer.
    "plain": ("""\
int helper(int x) { return x + 1; }
int f(int n) {
    int room[n + 1];
    room[n] = helper(n);
    if (n == 0) return 0;
    if (n < 3) return f(n - 1) + f(n - 1);
    return 1 + f(n - 1);
}
int main() {
    f(33);
    f(1);
}
""", """\
def helper(x):
    return x + 1
def f(n):
    helper(n)
    if n == 0:
        return 0
    if n < 3:
        return f(n - 1) + f(n - 1)
    return 1 + f(n - 1)
f(33)
f(1)
"""),
    # Four library frames between two calls: the list holds six of them. The first line of main
    # stops on the lambda's closing `};`, where its calls return.
    "std::function": ("""\
#include <functional>
using namespace std;
int main() {
    function<int(int)> f = [&](int n) {
        if (n == 0) return 1;
        if (n < 3) return f(n - 1) + f(n - 1);
        return 1 + f(n - 1);
    };
    f(12);
}
""", """\
def f(n):
    if n == 0:
        return 1
    if n < 3:
        return f(n - 1) + f(n - 1)
    return 1 + f(n - 1)
f(12)
"""),
}


@requires_cpp
@pytest.mark.parametrize("name", DEEP_RECURSIONS)
def test_a_deep_cpp_recursion_draws_the_same_tree_as_python(name: str) -> None:
    # The tree lost `main` past the listed frames and began again with a second root.
    cpp, python = DEEP_RECURSIONS[name]
    result = run_debugger(cpp, language="cpp")
    ours = result["algorithm"]["recursion_tree"]["nodes"]
    exact = run_debugger(python)["algorithm"]["recursion_tree"]["nodes"]

    def calls(nodes: list[dict]) -> list[tuple]:
        # C++ shows no result for `helper`, which never calls itself.
        return [(node["function"], node["parent"], node["return_value"] if node["function"] == "f" else None) for node in nodes[1:]]

    assert calls(ours) == calls(exact)
    steps = result["steps"]
    assert (steps[-1]["function"], steps[-1]["depth"]) == ("main", 1)
    # The call chain counts the calls GDB did not list, between `main` and the listed ones.
    chains = [step["views"]["call_tree"] for step in steps[:-1]]
    assert [len(chain["frames"]) + chain["hidden"] for chain in chains] == [step["depth"] for step in steps[1:]]
    assert {chain["frames"][0]["function"] for chain in chains} == {"main"} and any(chain["hidden"] for chain in chains)
