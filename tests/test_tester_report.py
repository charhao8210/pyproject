"""Fixes for the problems in the tester's report of 2026-12-24 (numbers are the report's)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.chooser import ranked_candidates
from app.containers import entry_text
from app.cpp_runner import _debuggable_source, _serialize_cpp_value
from app.main import app
from app.runner import run_debugger
from app.tracer import trace_code

requires_cpp = pytest.mark.skipif(
    not (shutil.which("g++") and shutil.which("gdb")),
    reason="g++ and gdb are required for C++ tracing tests",
)

HEAD = "#include <bits/stdc++.h>\nusing namespace std;\n"
NODE = "class Node:\n    def __init__(self, val, next=None):\n        self.val = val\n        self.next = next\n"
CPP_NODE = HEAD + "struct Node { int val; Node* next; };\n"


def _drawn(code: str, algorithm: str, variables: dict[str, str], stdin: str = "", language: str = "python") -> list[dict]:
    """Every step's drawing, with that algorithm and those variables picked before Run."""
    result = run_debugger(code, stdin_text=stdin, language=language, choice={"algorithm": algorithm, "variables": variables})
    assert result["status"] == "completed", result["error"]
    return [step["visualization"] for step in result["steps"]]


def _rows(view: dict) -> list[list[str]]:
    return [[item.get("text", "gap") for item in row["items"]] for row in view["rows"]]


def _labels(view: dict) -> dict[str, str]:
    return {name: item["text"] for row in view["rows"] for item in row["items"] for name in item.get("pointers", [])}


# 1. A long linked list


def test_a_long_linked_list_reaches_the_page() -> None:
    code = NODE + "head = None\nfor i in range(60):\n    head = Node(i, head)\n"
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/debug", json={"code": code, "choice": {"algorithm": "linked_list", "variables": {"node": "head"}}}
    )
    assert response.status_code == 200
    payload = response.json()
    view = payload["steps"][-1]["visualization"]
    assert _rows(view)[0][:3] == ["59", "58", "57"] and view["partial"]
    # What the runner leaves out still has its default.
    assert payload["capped"] == [] and payload["loop_stop_limit"] is None


def test_a_number_too_large_for_json_does_not_stop_the_answer() -> None:
    assert _serialize_cpp_value("1.0e+4000", "x") == {"type": "float", "value": "inf"}


def test_a_cycle_past_the_first_node_is_read_once() -> None:
    # 3 → 2 → 1 → 2 …: reversing a list by recursion, before `h->next = nullptr`.
    nodes = ["48 {val = 3, next = 0x20}"] + ["32 {val = 2, next = 0x10}", "16 {val = 1, next = 0x20}"] * 24
    value = _serialize_cpp_value("\n".join([f"@list {len(nodes)} 48 Node", *nodes]), "r")
    seen = []
    while value["type"] == "dict":
        seen.append(value["object_id"])
        value = next(entry["value"] for entry in value["entries"] if entry["key"]["value"] == "next")
    assert seen == [48, 32, 16] and value == {"type": "reference", "object_id": 32}


# 2 and 3. Containers of characters


def test_a_cpp_container_of_characters_is_decoded() -> None:
    value = _serialize_cpp_value('@stack 5\n"([\\"\\\\\'"', "st")
    assert [item["value"] for item in value["items"]] == ["(", "[", '"', "\\", "'"]
    assert not value.get("truncated")


def test_a_long_vector_of_characters_keeps_its_first_entries() -> None:
    value = _serialize_cpp_value(f'"{"x" * 50}"...@60', "st")
    assert value == {"type": "str", "value": "x" * 50, "truncated": True}


@requires_cpp
def test_a_stack_of_characters_is_drawn() -> None:
    code = HEAD + "int main() {\n    stack<char> st;\n    st.push('(');\n    st.push('[');\n    cout << st.top();\n}\n"
    last = _drawn(code, "stack", {"stack": "st"}, language="cpp")[-1]
    assert [entry["text"] for entry in last["entries"]] == ["'['", "'('"] and last["size"] == 2


@requires_cpp
def test_a_vector_of_characters_is_drawn_as_a_stack() -> None:
    code = HEAD + "int main() {\n    vector<char> st;\n    st.push_back('c');\n    st.push_back('a');\n    cout << st.back();\n}\n"
    views = _drawn(code, "stack", {"stack": "st"}, language="cpp")
    assert views[-1]["values"] == ["'c'", "'a'"] and not views[-1].get("carried")
    assert any(view.get("added") == [1] for view in views)


# 6. Freed nodes


def test_only_a_node_gets_its_own_operator_delete() -> None:
    source = "struct Node { int val; Node* next; };\nclass Item {\n    int x;\n    Item* next;\n};\nstruct Point { int x, y; };\nint main() {}\n"
    built = _debuggable_source(source)
    assert built.count("operator delete") == 2 and built.count("\n") == source.count("\n")
    assert "struct Point { int x, y; };" in built
    # A class's members stay private.
    assert built.split("\n")[1].rstrip().endswith("private:")
    own = "struct Node { Node* next; void operator delete(void* p) { ::operator delete(p); } };\n"
    assert _debuggable_source(own) == own


@requires_cpp
def test_a_deleted_node_is_freed_not_followed() -> None:
    code = CPP_NODE + """int main() {
    Node* head = nullptr;
    for (int i = 3; i; i--) head = new Node{i, head};
    Node* t = head->next;
    head->next = t->next;
    delete t;
    Node* other = new Node{9, nullptr};
    cout << head->next->val << other->val;
}
"""
    last = _drawn(code, "linked_list", {"node": "head"}, language="cpp")[-1]
    assert _rows(last) == [["1", "3"], ["9"]]
    # The new node does not get the freed one's address, so `t` is not drawn on it.
    assert _labels(last) == {"head": "1", "other": "9"}
    assert last["freed"] == ["t"] and "t" in last["uses"]


@requires_cpp
def test_a_list_freed_by_a_function_leaves_its_pointer_dangling() -> None:
    code = CPP_NODE + """void clear(Node* h) {
    while (h) {
        Node* t = h;
        h = h->next;
        delete t;
    }
}
int main() {
    Node* head = new Node{1, new Node{2, nullptr}};
    clear(head);
    cout << "done";
}
"""
    last = _drawn(code, "linked_list", {"node": "head"}, language="cpp")[-1]
    assert last["freed"] == ["head"] and last["rows"] == [] and not last.get("carried")


@requires_cpp
def test_a_link_to_a_freed_node_ends_the_row() -> None:
    code = HEAD + """class Node {
public:
    int val;
    Node* next;
    Node(int v, Node* n) : val(v), next(n) {}
};
int main() {
    Node* head = new Node(1, new Node(2, new Node(3, nullptr)));
    delete head->next;
    cout << head->val;
}
"""
    last = _drawn(code, "linked_list", {"node": "head"}, language="cpp")[-1]
    assert _rows(last) == [["1"]] and last["rows"][0]["end"] == {"kind": "freed"}


@requires_cpp
def test_free_marks_a_malloced_node_as_freed_too() -> None:
    code = CPP_NODE + """int main() {
    Node* head = (Node*) malloc(sizeof(Node));
    head->val = 5;
    head->next = nullptr;
    int* a = (int*) malloc(8);
    free(a);
    free(head);
    cout << "done";
}
"""
    last = _drawn(code, "linked_list", {"node": "head"}, language="cpp")[-1]
    assert last["freed"] == ["head"]


# 7. Calls that end by an exception

FAILING = """def f(n):
    if n == 0:
        return 1 // n
    return n * f(n - 1)
def g(n):
    try:
        return f(n)
    finally:
        n = 0
def safe(n):
    try:
        return g(n)
    except ZeroDivisionError:
        return -1
print(safe(1))
"""


def test_a_call_ended_by_an_exception_has_no_return_value() -> None:
    nodes = run_debugger(FAILING)["algorithm"]["recursion_tree"]["nodes"]
    ended = {node["label"]: (node["return_value"], node["exception"]) for node in nodes[1:]}
    assert ended == {
        "safe(1)": ("-1", None),
        "g(1)": (None, "ZeroDivisionError"),
        "f(1)": (None, "ZeroDivisionError"),
        "f(0)": (None, "ZeroDivisionError"),
    }


def test_returning_none_is_still_a_return_value() -> None:
    nodes = run_debugger("def f(n):\n    if n:\n        f(n - 1)\nf(1)\n")["algorithm"]["recursion_tree"]["nodes"]
    assert [(node["return_value"], node["exception"]) for node in nodes[1:]] == [("None", None), ("None", None)]


def test_a_call_left_by_exit_shows_neither() -> None:
    code = "def f(n):\n    try:\n        1 // n\n    except ZeroDivisionError:\n        exit()\nf(0)\n"
    node = run_debugger(code)["algorithm"]["recursion_tree"]["nodes"][1]
    assert node["return_value"] is None and node["exception"] is None


# 8. Triples in a queue


def test_a_short_tuple_is_written_out() -> None:
    assert entry_text([0, 1, 1], "python") == "(0, 1, 1)"
    assert entry_text([0, 0, 0], "python") == "(0, 0, 0)"
    assert entry_text([3, [0, 1]], "python") == "(3, (0, 1))"
    # A table of counts per entry still shows only its nonzero cells.
    assert entry_text([0, 0, 4, 0, 0, 0, 1], "python") == "[2]: 4  [6]: 1"
    assert entry_text([0] * 36, "cpp") == "全 0"


# 9. A last entry holding 0


@requires_cpp
def test_a_last_entry_the_program_wrote_is_drawn_even_when_it_is_zero() -> None:
    code = HEAD + """int a[1005], b[1005], c[10];
int main() {
    int n, i;
    cin >> n;
    for (i = 1; i <= n; i++) {
        cin >> a[i];
        c[i] = 0;
    }
    for (i = 0; i < n; i++) b[i] = a[i + 1];
    cout << a[n];
}
"""
    result = run_debugger(code, stdin_text="4\n3 -1 4 0\n", language="cpp", choice={"algorithm": "array", "variables": {"array": "a"}})
    last = result["steps"][-1]
    assert last["visualization"]["values"] == [0, 3, -1, 4, 0]
    assert last["views"]["array:c"]["values"] == [0, 0, 0, 0, 0]
    # A one-line loop also stops with i one past the end (before it starts, and when it ends).
    assert last["views"]["array:b"]["values"] == [3, -1, 4, 0]


def test_a_python_list_is_drawn_at_its_own_length() -> None:
    code = "n = int(input())\na = [0] + list(map(int, input().split()))\nprint(a[n])\n"
    assert _drawn(code, "array", {"array": "a"}, "4\n3 -1 4 0\n")[-1]["values"] == [0, 3, -1, 4, 0]


# 10 and 11. Containers and nodes inside an object

STACK = """class Stack:
    def __init__(self):
        self.items = []
        self.count = 0
    def push(self, x):
        self.items.append(x)
    def top(self):
        return self.items[-1]
    def pop(self):
        return self.items.pop()
"""
LINKED = NODE + """class LinkedList:
    def __init__(self):
        self.head = None
    def push(self, v):
        n = Node(v)
        n.next = self.head
        self.head = n
"""


def test_a_list_inside_an_object_can_be_picked() -> None:
    slots, likely = ranked_candidates(STACK + "s = Stack()\nother = Stack()\ns.push(1)\n", "python")
    assert slots["stack"] == ["s.items", "other.items"] == likely["stack"]
    assert "s.items" in slots["array"]
    # A counter is no container, and a class nobody makes an object of has nothing to draw.
    assert not any("count" in name for names in slots.values() for name in names)
    assert ranked_candidates(STACK, "python")[0]["stack"] == []


def test_a_node_inside_an_object_can_be_picked() -> None:
    slots, _ = ranked_candidates(LINKED + "l = LinkedList()\nl.push(1)\n", "python")
    assert slots["node"] == ["l.head", "n"]


def test_a_stack_inside_an_object_is_drawn_in_its_methods_too() -> None:
    code = STACK + "def main():\n    s = Stack()\n    other = Stack()\n    s.push('a')\n    s.push('b')\n    other.push('z')\n    s.top()\n    s.pop()\nmain()\n"
    result = run_debugger(code, choice={"algorithm": "stack", "variables": {"stack": "s.items"}})
    views = {step["line"]: step["visualization"] for step in result["steps"] if step["event"] == "line"}
    pushes = [step["visualization"] for step in result["steps"] if step["line"] == 6 and step["event"] == "line"]
    assert [view["values"] for view in pushes[:2]] == [["'a'"], ["'a'", "'b'"]]
    assert pushes[1]["added"] == [1] and not pushes[1].get("carried")
    assert pushes[1]["name"] == "s.items" and pushes[1]["uses"] == ["s.items"]
    # Another object's push is not this stack's: it stays as it was last seen.
    assert pushes[2]["values"] == ["'a'", "'b'"] and pushes[2].get("carried")
    assert views[8]["reading"] == [1]
    assert views[10]["values"] == ["'a'"]


def test_a_list_inside_an_object_is_drawn_from_its_head() -> None:
    code = LINKED + "l = LinkedList()\nfor v in [1, 2, 3]:\n    l.push(v)\nl.head = l.head.next\nprint(l.head.val)\n"
    views = _drawn(code, "linked_list", {"node": "l.head"})
    last = views[-1]
    assert _rows(last) == [["2", "1"]] and _labels(last) == {"l.head": "2"} and not last.get("carried")
    assert "l.head" in last["uses"]
    # Before the first push it is null, and in a method the same object gets one label only.
    assert any(view.get("nulls") == ["l.head"] and not view["rows"] for view in views)
    assert not any("self.head" in view.get("uses", []) for view in views)


def test_a_list_inside_an_object_local_to_main_keeps_moving_in_its_methods() -> None:
    code = LINKED + "def main():\n    l = LinkedList()\n    for v in [1, 2]:\n        l.push(v)\nmain()\n"
    views = _drawn(code, "linked_list", {"node": "l.head"})
    assert _rows(views[-2])[0] == ["2", "1"]
    assert any(_labels(view).get("self.head") == "2" for view in views if view.get("ready"))


# The page


def test_the_page_explains_an_answer_that_is_not_json() -> None:
    script = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    # `Unexpected token 'I', "Internal S"... is not valid JSON` told the tester nothing.
    assert script.count("await readAnswer(response)") == 2


def test_run_waits_for_the_variables_of_the_code() -> None:
    script = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    run = script.split("async function runCode()")[1].split("\n}\n")[0]
    assert run.index("await refreshCandidates()") < run.index("choice: state.choice")


# The end of a recursive C++ program


@requires_cpp
def test_a_local_container_is_not_called_out_of_scope_as_its_function_ends() -> None:
    code = CPP_NODE + """Node* rev(Node* h) {
    if (!h || !h->next) return h;
    Node* r = rev(h->next);
    h->next->next = h;
    h->next = nullptr;
    return r;
}
int main() {
    vector<int> a = {3, 1, 2};
    Node* head = nullptr;
    for (int i = 3; i; i--) head = new Node{i, head};
    head = rev(head);
    cout << head->val << a[0];
    return 0;
}
"""
    result = run_debugger(code, language="cpp", choice={"algorithm": "linked_list", "variables": {"node": "head"}})
    # The last two steps draw main as it returns, when GDB no longer lists its own containers.
    for step in result["steps"][-2:]:
        assert _rows(step["visualization"]) == [["3", "2", "1"]] and not step["visualization"].get("carried")
        assert step["views"]["array:a"]["values"] == [3, 1, 2] and not step["views"]["array:a"].get("carried")
    # In `rev` main's vector really is out of scope.
    inside = [step["views"]["array:a"] for step in result["steps"] if step["function"] == "rev" and step["event"] == "line"]
    assert inside and all(view["carried"] for view in inside)


# Second report, 2026-12-24: Chinese text, long traces, sorting with a key


def test_text_of_any_language_runs_whatever_the_code_page() -> None:
    code = "# 以 25 個位元表示棋盤，預先計算攻擊範圍，简体 é 😀\narr = ['答案', '𠮷 😀']\nprint(arr[1], input())\n"
    result = run_debugger(code, stdin_text="中文 é 简体 😀\n")
    assert result["status"] == "completed"
    assert result["steps"][-1]["stdout"] == "𠮷 😀 中文 é 简体 😀\n"
    assert [item["value"] for item in result["steps"][-1]["locals"]["arr"]["items"]] == ["答案", "𠮷 😀"]
    # Characters some readers take for the end of a line do not cut a step in two.
    split = run_debugger("s = 'a\\u2028b\\x85c'\nt = s\nprint(len(t))\n")
    assert [step["line"] for step in split["steps"]] == [1, 2, 3, 3]


@requires_cpp
def test_cpp_strings_show_text_of_any_language() -> None:
    code = '#include <iostream>\n#include <string>\nusing namespace std;\n// 中文註解\nint main() {\n    string s;\n    cin >> s;\n    string t = "答案é";\n    cout << t << s;\n    return 0;\n}\n'
    result = run_debugger(code, stdin_text="中文😀\n", language="cpp")
    shown = next(step["locals"] for step in result["steps"] if step["line"] == 9)
    assert (shown["s"]["value"], shown["t"]["value"]) == ("中文😀", "答案é")
    assert result["steps"][-1]["stdout"] == "答案é中文😀"


def test_a_crash_of_the_worker_is_not_shown_as_a_traceback(monkeypatch, capsys) -> None:
    trace = "Traceback (most recent call last):\n  File \"worker.py\", line 1, in main\nValueError: boom\n"
    monkeypatch.setattr("app.runner.subprocess.run", lambda command, **_: subprocess.CompletedProcess(command, 1, "", trace))
    response = TestClient(app).post("/api/debug", json={"code": "x = 1\n", "stdin": "", "language": "python"})
    assert response.status_code == 500
    assert "Traceback" not in response.text and "worker.py" not in response.text and "ValueError: boom" in response.text
    assert trace.strip() in capsys.readouterr().err  # the server's own window still has all of it


LONG_TRACE = """data = [(i * 37) % 101 for i in range(60)]
count = {}
for x in data:
    count[x] = count.get(x, 0) + 1
total = 0
for i in range(len(data)):
    for j in range(i + 1, len(data)):
        if data[i] > data[j]:
            total += 1
print(total)
"""


def test_a_long_trace_that_ends_is_not_called_tle() -> None:
    result = run_debugger(LONG_TRACE)
    assert (result["status"], len(result["steps"]), result["steps"][-1]["stdout"]) == ("completed", 4691, "844\n")


def test_the_worker_sends_each_step_once(monkeypatch) -> None:
    answers = []
    run = subprocess.run

    def recorded(*args, **kwargs):
        answers.append(run(*args, **kwargs))
        return answers[-1]

    monkeypatch.setattr("app.runner.subprocess.run", recorded)
    result = run_debugger("def f(n):\n    return 1 // n\nf(0)\n")
    assert len(answers[0].stdout) < 1000 and "steps" not in json.loads(answers[0].stdout)
    # The exception step added after the program ended is there too.
    assert result["steps"][-1]["event"] == "exception" and [step["step"] for step in result["steps"]] == list(range(len(result["steps"])))


SORT_WITH_KEY = """def key(p):
    return p % 10
b = []
a = [31, 12, 45, 23]
a.sort(key=key)
print(a)
"""


def test_a_list_is_drawn_while_its_sort_calls_the_key_function() -> None:
    result = run_debugger(SORT_WITH_KEY, choice={"algorithm": "sorting", "variables": {"array": "a"}})
    inside = [step for step in result["steps"] if step["function"] == "key"]
    assert len(inside) == 12
    for step in inside:
        assert [item["value"] for item in step["globals"]["a"]["items"]] == [31, 12, 45, 23]
        assert step["globals"]["b"]["items"] == []  # an empty list stays empty
    views = [step["visualization"] for step in inside]
    assert all(view["values"] == [31, 12, 45, 23] and not view["written"] for view in views[:-1])
    assert all(view["sorting"] for view in views[:-1]) and not any("sorting" in view for view in [views[-1], result["steps"][-1]["visualization"]])
    assert all(step["views"]["array:a"]["sorting"] for step in inside[:-1])
    # Sorted once the last call is back: the entries that hold another value are marked.
    assert (views[-1]["values"], views[-1]["written"]) == ([31, 12, 23, 45], [2, 3])


def test_a_list_of_rows_is_drawn_while_it_is_sorted_by_a_lambda() -> None:
    code = "pairs = [[3, 'c'], [1, 'a'], [2, 'b']]\nfirst = pairs[0]\npairs.sort(key=lambda p: p[0])\nprint(pairs)\n"
    result = run_debugger(code, choice={"algorithm": "sorting", "variables": {"array": "pairs"}})
    views = [step["visualization"] for step in result["steps"] if step["function"] == "<lambda>"]
    assert views and all(view["rows"] == [[3, "c"], [1, "a"], [2, "b"]] for view in views[:-1])
    assert views[-1]["rows"] == [[1, "a"], [2, "b"], [3, "c"]] and views[-1]["written"]


def test_a_program_with_a_very_large_trace_runs_on_unrecorded() -> None:
    # `on_step` answers True once the trace is as large as it may get.
    result = trace_code("total = 0\nfor i in range(20):\n    total += i\nprint(total)\n", on_step=lambda step: step["step"] == 9)
    assert (result["status"], len(result["steps"])) == ("completed", 10) and result["total_steps"] > 40


# The page


def _static(name: str) -> str:
    return (Path(__file__).resolve().parents[1] / "app" / "static" / name).read_text(encoding="utf-8")


def test_the_two_kinds_of_tle_are_named_apart() -> None:
    assert '"TLE · time limit"' in _static("app.js") and "TLE · step limit" not in _static("app.js")


def test_a_running_sort_is_named_beside_the_view() -> None:
    assert '"sorting…"' in _static("app.js") and 'term: "sorting…"' in _static("terms.js")


def test_freed_nodes_and_calls_ended_by_an_exception_have_their_own_mark() -> None:
    script, style, terms = _static("app.js"), _static("style.css"), _static("terms.js")
    assert "view.freed" in script and 'row.end.kind === "freed"' in script and "node.exception" in script
    for selector in (".list-node.is-freed", ".recursion-node.failed rect", ".legend-swatch.failed"):
        assert selector in style
    assert 'term: "已釋放"' in terms and 'term: "Exception"' in terms
