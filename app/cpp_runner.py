from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .analyzer import analyze_execution
from .loops import loop_ranges
from .cpp_source import (
    CAST_SAFE_TYPES,
    TREE_KINDS,
    SourceModel,
    ValueSpec,
    analyze_source,
    _normalize_type,
    classify_type,
    expand_aliases,
    fixed_array_type,
    node_bodies,
    strip_code,
    template_arguments,
)
from .linked_list import FREED_NODE
from .serializer import is_zero, trailing_fill


CPP_FILENAME = "program.cpp"
PRELUDE_FILENAME = "pvdbg_prelude.hpp"
EXECUTABLE_NAME = "program.exe" if os.name == "nt" else "program"
BEGIN_MARKER = "__PVDBG_BEGIN__"
ARGS_MARKER = "__PVDBG_ARGS__"
LOCALS_MARKER = "__PVDBG_LOCALS__"
STACK_MARKER = "__PVDBG_STACK__"
END_MARKER = "__PVDBG_END__"
LIMIT_MARKER = "__PVDBG_STEP_LIMIT__"
VECTOR_MARKER = "__PVDBG_VECTOR__"
GLOBAL_MARKER = "__PVDBG_GLOBAL__"
VECTOR_END_MARKER = "__PVDBG_VECTOR_END__"
SCOPE_MARKER = "__PVDBG_SCOPE__"
SCOPE_END_MARKER = "__PVDBG_SCOPE_END__"
TYPE_MARKER = "__PVDBG_TYPE__"
SYMBOL_MARKER = "__PVDBG_SYMBOL__"
# Printed by the extra stops inside a one-line loop (`while(t--) solve();`).
REPEAT_MARKER = "__PVDBG_REPEAT__"
# Printed by the last stop of a loop line that is then switched off.
CAPPED_MARKER = "__PVDBG_CAPPED__"
# Printed by the stop where a recursive function returns, before the value it returns.
RETURN_MARKER = "__PVDBG_RETURN__"
# Stops per line inside a loop: a long loop runs on unseen after that, so the trace still
# reaches the end of the program (the user's knapsack, 990 runs a line, stays whole).
MAX_LOOP_LINE_STOPS = 1000
# Extra stops per one-line loop line before they are switched off: an input loop over
# 2e5 numbers would otherwise spend the whole time limit reading.
MAX_REPEAT_STOPS = 150
TAIL_MARKER = "@tail"
TABLE_MARKER = "@rows"
HEAP_MARKER = "@heap"
CHAR_TABLE_MARKER = "@chars"
LIST_MARKER = "@list"
HOME_MARKER = "@home"
# Printed instead of a global that no line has touched since the previous stop.
SAME_VALUE = "@same"
MAX_VALUE_ITEMS = 50
# The innermost frames listed at a stop, library ones included (`_place_in_stack` counts the rest).
MAX_STACK_FRAMES = 30
# Prints the address of the call a stop is in: the same during the whole call, and lower for every
# call it makes. GDB's own `$fp` follows the stack pointer on Windows, which `int a[n];` moves.
FRAME_ADDRESS_COMMANDS = (
    "if $_isvoid($rbp)", "output (long long) $fp", "else", "output (long long) $rbp", "end", "echo \\n",
)
MAX_TABLE_ROWS = 30
MAX_TABLE_COLUMNS = 40
UNREADABLE_VALUES = ("<optimized out>", "<unavailable>", "<error")
# Static initialization and atexit destructor thunks attribute their code to
# global declaration lines; they are not user execution steps.
COMPILER_GENERATED_FUNCTION = re.compile(
    # GCC 16 names a global's destructor thunk after it (`__tcfgraph`), older ones `__tcf_0`.
    r"^(?:__static_initialization_and_destruction_\d+|_GLOBAL__sub_I_|__tcf\w*|__cxx_global_var_init)"
)

# Force stdout to be unbuffered so output appears at the step that produced it
# and survives a crash or timeout. It is injected with `-include`, so user line
# numbers are unchanged.
UNBUFFERED_OUTPUT_PRELUDE = """#include <cstdio>
#include <cstring>
#include <iostream>

namespace {
struct PvdbgUnbufferedOutput {
    PvdbgUnbufferedOutput() {
        std::setvbuf(stdout, nullptr, _IONBF, 0);
        std::cout.setf(std::ios::unitbuf);
    }
} pvdbg_unbuffered_output;
}

// Called from GDB: the size of a buffer up to and including its last nonzero byte.
// Eight bytes a step instead of `optimize("O2")`: optimised code gives the file location lists,
// and GDB 17 then trusts them and puts a breakpoint on `int f(int n) {` before `n` is stored.
extern "C" __attribute__((used, noinline))
unsigned long long pvdbg_used_bytes(const unsigned char *data, unsigned long long size) {
    unsigned long long word;
    while (size >= 8 && (__builtin_memcpy(&word, data + size - 8, 8), word == 0)) size -= 8;
    while (size > 0 && data[size - 1] == 0) --size;
    return size;
}

// What `delete node` runs (`_debuggable_source` declares it in every node struct). The memory is
// kept and filled with the mark Windows leaves in freed memory: a pointer still holding the
// address can be told apart, and no later node gets the same address.
extern "C" __attribute__((used, noinline))
void pvdbg_release(void *node, __SIZE_TYPE__ size) {
    static int kept = 0;
    // shortcut: past 100000 nodes the memory is really freed, and a pointer left on such a node
    // reads garbage; raise it if a program that long is ever traced.
    if (!node || ++kept > 100000) { ::operator delete(node); return; }
    for (; size >= 4; size -= 4) std::memcpy((char *) node + size - 4, "\xee\xfe\xee\xfe", 4);
}
// `free(node)` does the same for a struct with a `next`; any other pointer goes to the library's.
template <class T> auto free(T *node) -> decltype((void) node->next) { pvdbg_release(node, sizeof(T)); }

// Called from GDB: how many linked list nodes from `node` can be read along `next` (at most
// `limit`, stopping at null, at memory that is not readable, at a freed node, which sets
// `pvdbg_freed`, or back at the start). GDB aborts a whole stop on one unreadable address, and
// an uninitialised `Node *p;` holds one.
int pvdbg_freed = 0;
#ifdef _WIN32
// kernel32's VirtualQuery under another name, so a program including <windows.h> still compiles.
extern "C" unsigned long long pvdbg_virtual_query(const void *, void *, unsigned long long) __asm__("VirtualQuery");
#endif
extern "C" __attribute__((used, noinline))
int pvdbg_chain(const char *node, unsigned long long next_offset, unsigned long long size, int limit) {
    const char *start = node;
    int count = 0;
    pvdbg_freed = 0;
    while (node && count < limit) {
#ifdef _WIN32
        // MEMORY_BASIC_INFORMATION (x64): base, allocation base, protect, region size, state, protect.
        unsigned long long info[6];
        if (!pvdbg_virtual_query(node, info, sizeof info)) break;
        unsigned int state = ((unsigned int *) info)[8], protect = ((unsigned int *) info)[9];
        if (state != 0x1000 || !protect || (protect & 0x101)) break;
        if ((unsigned long long) (node - (const char *) info[0]) + size > info[3]) break;
#endif
        // shortcut: elsewhere nodes are not checked, so a garbage pointer ends the trace with a
        // debugger error; add an mincore/pipe check if the app runs off Windows.
        unsigned long long marked = 0;
        while (marked + 4 <= size && !std::memcmp(node + marked, "\xee\xfe\xee\xfe", 4)) marked += 4;
        if (marked + 4 > size) { pvdbg_freed = 1; break; }
        ++count;
        node = *(const char *const *) (node + next_offset);
        if (node == start) break;
    }
    return count;
}
"""


@dataclass
class _Discovery:
    break_lines: list[int] = field(default_factory=list)
    # Local names GDB reports in scope at each breakpoint. A missing entry means
    # the scope is unknown, so no extraction commands are generated there.
    scopes: dict[int, frozenset[str]] = field(default_factory=dict)
    global_specs: list[ValueSpec] = field(default_factory=list)
    # Lines whose breakpoint has several locations; one can sit in another line's code.
    multi_location: set[int] = field(default_factory=set)
    # One-line loops (`while(t--) solve();`): the line's other code addresses (its
    # condition, its body, `i++`), where GDB stops on every iteration as well.
    repeat_addresses: dict[int, list[int]] = field(default_factory=dict)
    # Where each recursive function (and `main`) starts to leave: address → closing line.
    # `scopes` has the local names in scope there under the address.
    returns: dict[int, int] = field(default_factory=dict)


class CppCompilationError(ValueError):
    def __init__(self, output: str) -> None:
        super().__init__(output)
        self.issues = compiler_issues(output)


_COMPILER_ERROR = re.compile(
    r"^<user_code\.cpp>:(\d+):(\d+):\s*(?:fatal\s+)?error:\s*(.+)$",
    re.MULTILINE,
)


def compiler_issues(output: str) -> list[dict[str, str | int]]:
    """Pull `file:line:column: error: message` entries out of g++ output."""
    return [
        {"line": int(line), "column": int(column), "message": message.strip()}
        for line, column, message in _COMPILER_ERROR.findall(output)
    ]


class CppToolchainError(RuntimeError):
    pass


class CppExecutionTimeoutError(TimeoutError):
    pass


def run_cpp_debugger(
    source: str,
    *,
    stdin_text: str = "",
    timeout_seconds: float = 3.0,
    max_steps: int = 5_000,
    extra_views: Iterable[str] = (),
    choice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    compiler = shutil.which("g++")
    debugger = shutil.which("gdb")
    if not compiler or not debugger:
        missing = "g++" if not compiler else "gdb"
        raise CppToolchainError(
            f"C++ debugging requires {missing} to be installed and available on PATH."
        )
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")

    model = analyze_source(source)
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        with tempfile.TemporaryDirectory(
            prefix="visual-debugger-cpp-",
            dir=_work_folder(),
            ignore_cleanup_errors=True,
        ) as directory:
            workdir = Path(directory)
            source_path = workdir / CPP_FILENAME
            executable_path = workdir / EXECUTABLE_NAME
            source_path.write_text(_debuggable_source(source), encoding="utf-8")
            (workdir / PRELUDE_FILENAME).write_text(UNBUFFERED_OUTPUT_PRELUDE, encoding="utf-8")
            (workdir / "input.txt").write_text(stdin_text, encoding="utf-8")

            _compile_source(
                compiler,
                source_path,
                executable_path,
                workdir,
                creation_flags,
            )
            one_line_loops = {loop.first_line for loop in loop_ranges(source, "cpp") if loop.first_line == loop.last_line}
            line_table = (
                _line_table(executable_path, workdir, creation_flags) if one_line_loops or model.recursive else {}
            )
            discovery = _discover(
                debugger,
                executable_path,
                source,
                model,
                workdir,
                creation_flags,
                {line: line_table[line] for line in sorted(one_line_loops) if len(line_table.get(line, ())) > 1},
                _return_addresses(model, line_table, executable_path, workdir, creation_flags),
            )
            trace_output, trace_errors, timed_out = _run_trace(
                debugger,
                executable_path,
                discovery.break_lines,
                _extraction_plan(model, discovery, source),
                discovery.repeat_addresses,
                max_steps,
                timeout_seconds,
                workdir,
                creation_flags,
                _loop_lines(source, discovery.break_lines),
                {address: (line, model.recursive[line]) for address, line in discovery.returns.items()},
            )
    except subprocess.TimeoutExpired as error:
        raise CppExecutionTimeoutError(
            f"C++ execution exceeded the {timeout_seconds:g} second timeout."
        ) from error

    steps, stdout, incomplete_line = _parse_trace(trace_output, model)
    # Loop lines that stopped being traced, and the step of their last stop.
    capped = [{"line": step["line"], "step": step["step"]} for step in steps if step.pop("capped", False)]
    status, error = _execution_status(trace_output, trace_errors)
    if timed_out:
        status = "timeout"
        error = {
            "type": "TimeoutError",
            "message": f"C++ execution exceeded the {timeout_seconds:g} second timeout.",
        }
    elif LIMIT_MARKER in trace_output:
        status = "step_limit"
        error = {
            "type": "StepLimitExceeded",
            "message": "Execution stopped: step limit exceeded",
        }
    elif incomplete_line is not None and status == "completed":
        status = "exception"
        error = _debugger_error(incomplete_line, trace_errors)
    if steps:
        # The last stop keeps the output from before its line; the analyzer shows each step's
        # output after its line, and `stdout` (all of it) on the last step.
        if error:
            steps[-1]["exception"] = error
            steps[-1]["event"] = "exception" if status == "exception" else "stopped"
    elif stdout or error:
        steps.append(
            {
                "step": 0,
                "event": "exception" if error else "return",
                "filename": "<user_code.cpp>",
                "function": "<program>",
                "line": 1,
                "locals": {},
                "globals": {},
                "stack": [],
                "stdout": stdout,
                **({"exception": error} if error else {}),
            }
        )

    result = {
        "source": source,
        "stdin": stdin_text,
        "language": "cpp",
        "steps": steps,
        "status": status,
        "error": error,
        "capped": capped,
        "loop_stop_limit": MAX_LOOP_LINE_STOPS,
    }
    result["algorithm"] = analyze_execution(
        source, steps, language="cpp", extra_views=extra_views, choice=choice, final_stdout=stdout
    )
    return result


def _work_folder() -> str | None:
    """The folder to compile and trace in; None is the user's own temporary folder.

    MSYS2's assembler and GDB cannot open a path with Chinese letters, which every temporary
    folder of a user named in Chinese has (`C:\\Users\\王小明\\AppData\\…`).
    """
    if os.name == "nt" and not tempfile.gettempdir().isascii():
        return os.environ.get("PUBLIC")
    return None


def _debuggable_source(source: str) -> str:
    """Drop optimisation requests that override `-O0`, and let `delete` of a linked list node
    mark it as freed (`pvdbg_release`), keeping every line where it was.

    Contest code often starts with `#pragma GCC optimize("O3")`: the compiled program then
    keeps variables in registers (`mid` vanishes, `flag` reads garbage) and runs its lines out
    of order, so the trace stops making sense.
    """
    source = re.sub(r"^[ \t]*#[ \t]*pragma[ \t]+GCC[ \t]+optimize\b.*$", "", source, flags=re.MULTILINE)
    source = re.sub(r"__attribute__\s*\(\(\s*optimize\s*\([^()]*\)\s*\)\)", "", source)
    text = strip_code(source)
    if re.search(r"\boperator\s+delete\b", text):
        return source  # the program frees its nodes its own way
    release = 'static void operator delete(void *, __SIZE_TYPE__) __asm__("pvdbg_release");'
    for keyword, start in reversed(node_bodies(text)):
        declaration = f"public: {release} private:" if keyword == "class" else release
        source = f"{source[:start]} {declaration}{source[start:]}"
    return source


def _compile_source(
    compiler: str,
    source_path: Path,
    executable_path: Path,
    workdir: Path,
    creation_flags: int,
) -> None:
    completed = subprocess.run(
        [
            compiler,
            "-std=c++17",
            "-g",
            # DWARF 4: MinGW's objdump misnames DWARF 5 line-table files, and
            # `_line_table` reads that table.
            "-gdwarf-4",
            "-O0",
            # Bounds-check `v[i]` and friends: an out-of-range read aborts instead of printing garbage.
            "-D_GLIBCXX_ASSERTIONS",
            "-fno-omit-frame-pointer",
            "-include",
            PRELUDE_FILENAME,
            str(source_path.name),
            # A fixed load address: the one-line loop stops are `break *0x…` on addresses
            # read from the file, which GDB does not move when the image is relocated.
            "-Wl,--disable-dynamicbase" if os.name == "nt" else "-no-pie",
            "-o",
            str(executable_path.name),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=12,
        cwd=workdir,
        env={**os.environ, "TMP": str(workdir), "TEMP": str(workdir), "TMPDIR": str(workdir)},
        creationflags=creation_flags,
        check=False,
    )
    if completed.returncode == 0:
        return
    detail = completed.stderr.strip() or completed.stdout.strip() or "Compilation failed."
    detail = detail.replace(str(source_path), "<user_code.cpp>")
    detail = detail.replace(source_path.name, "<user_code.cpp>")
    raise CppCompilationError(detail[:12_000])


def _discover(
    debugger: str,
    executable_path: Path,
    source: str,
    model: SourceModel,
    workdir: Path,
    creation_flags: int,
    loop_addresses: dict[int, list[int]] | None = None,
    return_addresses: dict[int, int] | None = None,
) -> _Discovery:
    """Find breakpoint lines, DWARF scopes, and the types of namespace-scope variables."""
    candidates = _candidate_lines(source)
    if not candidates:
        return _Discovery()
    loop_addresses = loop_addresses or {}
    setup = [
        "set pagination off",
        "set confirm off",
        "set breakpoint pending off",
        "set print thread-events off",
        "set width 0",
    ]
    # One script per line: a failing command aborts the rest of its script, and newer GDBs
    # refuse a line without code (`int g = 0;` → "No compiled code for line 3") instead of
    # sliding to the next function, which used to stop every later breakpoint.
    # shortcut: one `-x bN` per line keeps the command line under Windows' 32K limit only up
    # to about 3000 code lines; batch the scripts if longer sources must work.
    scripts: list[str] = [argument for command in setup for argument in ("-ex", command)]
    for line in candidates:
        (workdir / f"b{line}").write_text(
            "\n".join(
                [
                    f"break {CPP_FILENAME}:{line}",
                    # A multi-location breakpoint is reported under the requested line even when
                    # GDB moved it to a later one (a global declaration slides into the next
                    # function); the listing names the real line.
                    "info breakpoints $bpnum",
                    f"echo {SCOPE_MARKER}{line}\\n",
                    f"info scope {CPP_FILENAME}:{line}",
                    f"echo {SCOPE_END_MARKER}\\n",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        scripts.extend(["-x", f"b{line}"])
    symbols = [
        command
        for line, addresses in loop_addresses.items()
        for address in addresses
        for command in (f"echo {SYMBOL_MARKER}{line} {address:#x}\\n", f"info symbol {address:#x}")
    ]
    if symbols:
        (workdir / "symbols.gdb").write_text("\n".join(symbols) + "\n", encoding="utf-8")
        scripts.extend(["-x", "symbols.gdb"])
    for address in return_addresses or {}:
        for command in (f"echo {RETURN_MARKER}{address}\\n", f"info scope *{address:#x}", f"echo {SCOPE_END_MARKER}\\n"):
            scripts.extend(["-ex", command])
    # Each -ex command is isolated: an unknown name only fails its own whatis.
    type_queries: list[str] = []
    for candidate in model.globals:
        type_queries.extend(
            ["-ex", f"echo {TYPE_MARKER}{candidate.name}\\n", "-ex", f"whatis {candidate.name}"]
        )
    completed = subprocess.run(
        [
            debugger,
            "-q",
            "-batch",
            *PLAIN_VALUES,
            *scripts,
            *type_queries,
            executable_path.name,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
        cwd=workdir,
        creationflags=creation_flags,
        check=False,
    )
    output = completed.stdout
    source_line_count = len(source.splitlines())

    break_pattern = re.compile(
        rf"Breakpoint\s+\d+\s+at\s+[^\n]*?(?:file\s+{re.escape(CPP_FILENAME)},\s+line\s+(\d+)"
        rf"|{re.escape(CPP_FILENAME)}:(\d+)\.\s+\(\d+\s+locations\))",
        re.IGNORECASE,
    )
    scope_pattern = re.compile(
        rf"{SCOPE_MARKER}(\d+)\r?\n(.*?){SCOPE_END_MARKER}",
        re.DOTALL,
    )
    discovery = _Discovery()
    break_lines: set[int] = set()
    break_addresses: dict[int, int] = {}
    cursor = 0
    for match in scope_pattern.finditer(output):
        segment = output[cursor : match.start()]
        resolved = break_pattern.findall(segment)
        cursor = match.end()
        if not resolved:
            continue
        located = re.search(rf"\bat\s+{re.escape(CPP_FILENAME)}:(\d+)\s*$", segment, re.MULTILINE)
        line = int(located.group(1)) if located else int(resolved[-1][0] or resolved[-1][1])
        if not 1 <= line <= source_line_count:
            continue
        break_lines.add(line)
        if resolved[-1][1]:
            discovery.multi_location.add(line)
        address = re.search(rf"Breakpoint\s+\d+\s+at\s+(0x[0-9a-f]+):\s+file\s+{re.escape(CPP_FILENAME)},\s+line\s+{line}\.", segment)
        if address:
            break_addresses[line] = int(address.group(1), 16)
        body = match.group(2)
        if "Scope for" in body or "no locals" in body.lower():
            names = frozenset(re.findall(r"^Symbol\s+([A-Za-z_]\w*)\s+is\b", body, re.MULTILINE))
            discovery.scopes[line] = discovery.scopes.get(line, frozenset()) | names
    for address, body in re.findall(rf"{RETURN_MARKER}(\d+)\r?\n(.*?){SCOPE_END_MARKER}", output, re.DOTALL):
        discovery.returns[int(address)] = (return_addresses or {})[int(address)]
        discovery.scopes[int(address)] = frozenset(re.findall(r"^Symbol\s+([A-Za-z_]\w*)\s+is\b", body, re.MULTILINE))
    discovery.break_lines = sorted(break_lines)
    discovery.repeat_addresses = _repeat_addresses(output, loop_addresses, break_addresses, discovery.multi_location)

    types = dict(
        re.findall(rf"{TYPE_MARKER}([A-Za-z_]\w*)\r?\ntype = ([^\r\n]+)", output)
    )
    for candidate in model.globals:
        type_text = types.get(candidate.name)
        if not type_text:
            continue
        dimensions = re.search(r"(?:\s*\[\d*\])+\s*$", type_text)
        base = type_text[: dimensions.start()] if dimensions else type_text
        dimension_count = dimensions.group(0).count("[") if dimensions else 0
        classified = classify_type(base, dimension_count, model.aliases, model.node_types)
        if classified is None:
            continue
        kind, element, row_type = classified
        discovery.global_specs.append(
            ValueSpec(
                name=candidate.name,
                kind=kind,
                element=element,
                # GDB's own element type (`long long`) is safe to cast to even when a macro
                # renames `int` in the source.
                row_type=row_type if model.raw_casts or kind in TREE_KINDS else "",
                declaration_line=candidate.declaration_line,
                ready_line=candidate.declaration_line,
            )
        )
    return discovery


def _objdump(options: list[str], executable_path: Path, workdir: Path, creation_flags: int) -> str:
    """objdump's output, or nothing when it is missing or fails: only extra stops need it."""
    objdump = shutil.which("objdump")
    if not objdump:
        return ""
    try:
        return subprocess.run(
            [objdump, *options, executable_path.name],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            cwd=workdir,
            creationflags=creation_flags,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _line_table(executable_path: Path, workdir: Path, creation_flags: int) -> dict[int, list[int]]:
    """Every statement address the line table gives each line.

    GDB merges a line's entries, so `break file:line` stops once, before a one-line loop;
    objdump lists them all (`while(t--) solve();`: the jump, the call, the condition).
    """
    addresses: dict[int, set[int]] = {}
    for match in re.finditer(
        rf"^{re.escape(CPP_FILENAME)}\s+(\d+)\s+(0x[0-9a-f]+)(?:\s+\d+)?\s+x\s*$",
        _objdump(["--dwarf=decodedline"], executable_path, workdir, creation_flags),
        re.MULTILINE,
    ):
        addresses.setdefault(int(match.group(1)), set()).add(int(match.group(2), 16))
    return {line: sorted(found) for line, found in addresses.items()}


# The instructions that take a frame down before `ret`.
_FRAME_TEARDOWN = re.compile(r"(?:pop|leave|add\s+\$0x[0-9a-f]+,%rsp|lea\s+[^,]*\(%rbp\),%rsp)")


def _return_addresses(
    model: SourceModel,
    line_table: dict[int, list[int]],
    executable_path: Path,
    workdir: Path,
    creation_flags: int,
) -> dict[int, int]:
    """Where each recursive function (and `main`) starts to leave → the line of its closing brace.

    The lines alone never show a call returning (`return n + f(n - 1);` has one stop, before the
    call). At this address the value is already in its register and destructors have run, but the
    frame is still whole: at `ret` itself MinGW's unwind data loses the callers.
    """
    closing = {address: line for line in model.recursive for address in line_table.get(line, ())}
    if not closing:
        return {}
    listing = _objdump(["-d", "--no-show-raw-insn"], executable_path, workdir, creation_flags)
    # `_return_value_commands` names x86-64 registers.
    if "x86-64" not in listing[:300]:
        return {}
    found: dict[int, int] = {}
    for function in re.split(r"\n\s*\n", listing):
        code = [
            (int(address, 16), instruction)
            for address, instruction in re.findall(r"^\s*([0-9a-f]+):\s+(\S.*)$", function, re.MULTILINE)
        ]
        # The function's own closing line is its last one: it can also have code on that of a
        # lambda written in it, while the lambda's code never reaches the function's.
        line = max((closing[address] for address, _ in code if address in closing), default=None)
        symbol = re.search(r"<(?:_ZL?\d+)?(\w+)", function)
        if line is None or (symbol and COMPILER_GENERATED_FUNCTION.match(symbol.group(1))):
            continue
        for position, (_, instruction) in enumerate(code):
            if not re.match(r"(?:repz |bnd )?retq?\b", instruction):
                continue
            while position and _FRAME_TEARDOWN.match(code[position - 1][1]):
                position -= 1
            found[code[position][0]] = line
    return found


def _return_value_commands(return_type: str) -> list[str]:
    """Print the value a function of this type is returning; nothing for types not read."""
    if return_type == "bool":
        return ["output (bool) ($rax & 255)"]
    if return_type == "float":
        return ["output $xmm0.v4_float[0]"]
    if return_type == "double":
        return ["output $xmm0.v2_double[0]"]
    if return_type == "string":
        return ["output *(const char **) $rax"]
    vector = re.fullmatch(r"vector<([\w ]+)>", return_type)
    if vector and vector.group(1) in CAST_SAFE_TYPES:
        # The caller's object, whose address is returned: {start, finish, end_of_storage}.
        pointers = f"(({vector.group(1)} **) $rax)"
        return _range_commands(f"{pointers}[0]", f"{pointers}[1]", MAX_VALUE_ITEMS)
    if return_type in CAST_SAFE_TYPES and return_type != "long double":
        return [f"output ({return_type}) $rax"]
    return []


def _repeat_addresses(
    output: str,
    loop_addresses: dict[int, list[int]],
    break_addresses: dict[int, int],
    multi_location: set[int],
) -> dict[int, list[int]]:
    """The addresses after a one-line loop's breakpoint that lie in the same function.

    A lambda written on the line has code of its own there, where the line's
    extraction commands would name the wrong frame's variables and kill the trace.
    """
    symbols = {
        (int(line), int(address, 16)): name
        for line, address, name in re.findall(
            rf"{SYMBOL_MARKER}(\d+) (0x[0-9a-f]+)\r?\n(.+?)(?: \+ \d+)? in section",
            output,
        )
    }
    result: dict[int, list[int]] = {}
    for line, addresses in loop_addresses.items():
        start = break_addresses.get(line)
        if start is None or line in multi_location or (line, start) not in symbols:
            continue
        function = symbols[(line, start)]
        extra = [address for address in addresses if address > start and symbols.get((line, address)) == function]
        if extra:
            result[line] = extra
    return result


def _loop_lines(source: str, break_lines: Iterable[int]) -> set[int]:
    """Breakpoint lines inside a loop (its header included): the ones `MAX_LOOP_LINE_STOPS` caps."""
    loops = loop_ranges(source, "cpp")
    return {line for line in break_lines if any(loop.first_line <= line <= loop.last_line for loop in loops)}


def _candidate_lines(source: str) -> list[int]:
    candidates: list[int] = []
    for line_number, raw_line in enumerate(strip_code(source).split("\n"), start=1):
        line = raw_line.strip()
        if (
            not line
            or line.startswith(("using ", "namespace ", "template"))
            or re.fullmatch(r"[{};]+", line)
        ):
            continue
        candidates.append(line_number)
    return candidates


def _extraction_plan(
    model: SourceModel,
    discovery: _Discovery,
    source: str,
) -> dict[int, list[str]]:
    """Generate the value-extraction commands that are safe at each breakpoint.

    `plan[0]` holds setup commands that run once before the program starts.
    """
    plan: dict[int, list[str]] = {}
    # Reading a global is the slow part of a stop (GDB loops over table rows, and the
    # zero-tail scan is an inferior call), so each global is re-read only after a line
    # that names it has run, or after any line of a function that could alias it
    # through an array, pointer, or reference parameter. Other stops print `@same`.
    code = strip_code(source)
    code_lines = code.split("\n")
    aliasing_lines = _aliasing_function_lines(code, model)
    alias_names = _alias_variables(code)
    # Arrays a pointer parameter (`int a[]`) can point into, and containers a `vector<int> &v`
    # parameter can be another name of, each with a number of its own.
    containers = [spec for spec in model.vectors if spec.kind != "home"]
    homes: list[ValueSpec] = []
    if any(_is_pointer(spec) for spec in containers):
        homes = [spec for spec in (*model.vectors, *discovery.global_specs) if spec.kind == "home" or (spec in discovery.global_specs and spec.kind in {"array", "matrix"})]
    referred = {(spec.kind, spec.element, spec.row_type) for spec in containers if spec.parameter and spec.reference}
    homes += [spec for spec in (*containers, *discovery.global_specs) if not spec.reference and spec not in homes and (spec.kind, spec.element, spec.row_type) in referred]
    # Local containers are cached the same way, plus their address: another call of the
    # function (recursion, a sibling call) holds a different object under the same name.
    # Parameters, range-for variables, and references are always re-read: they can name a
    # different object at the same address, or one written under another name.
    local_cached = {
        spec.name
        for spec in containers
        if _cacheable_local(spec, code_lines, alias_names)
    } - {
        spec.name
        for spec in containers
        if not _cacheable_local(spec, code_lines, alias_names)
    }
    cached = [
        *(f"$pv_dirty_{spec.name}" for spec in discovery.global_specs if spec.kind != "list"),
        *(f"$pv_ldirty_{name}" for name in sorted(local_cached)),
    ]
    plan[0] = [
        *(f"set {flag} = 1" for flag in cached),
        *(f"set {flag.replace('dirty_', 'wsp_')} = 0" for flag in cached),
        *(f"set $pv_laddr_{name} = 0" for name in sorted(local_cached)),
        *(
            command for number, spec in enumerate(homes)
            for command in _home_commands(number, spec.name if spec in discovery.global_specs else None)
        ),
    ]
    # Once a loop line stops being traced (`MAX_LOOP_LINE_STOPS`), its writes mark nothing,
    # so every stop after that reads every cached value again (`_run_trace`).
    plan[-1] = [f"set {flag} = 1" for flag in cached]
    # `m[k]` inserts into a map, so only these containers are read by a subscript.
    subscript_reads = {spec.name for spec in (*discovery.global_specs, *containers) if spec.kind in INDEXED_KINDS} - {
        spec.name for spec in (*discovery.global_specs, *containers) if spec.kind not in INDEXED_KINDS
    }
    # Functions and lambdas a statement can call (or hand to `sort`); an `operator<` can be
    # entered from any container call, so then every writing statement counts.
    user_functions = sorted(
        {
            *re.findall(r"\b([A-Za-z_]\w*)\s*\([^()]*\)\s*(?:const\s*)?\{", code),
            *re.findall(r"\b([A-Za-z_]\w*)\s*=\s*\[[^\]]*\]\s*\(", code),
        }
        - {"if", "for", "while", "switch", "catch", "main"}
    )
    user_operators = bool(re.search(r"\boperator\b", code))
    # Values some calling statement writes: only their reads compare stack pointers.
    sticky_flags: set[str] = set()
    alias_blocks = {
        alias: {
            model.block_for_line(number)
            for number, text in enumerate(code_lines, start=1)
            if re.search(rf"[&*]\s*{re.escape(alias)}\s*[=:]|\bauto\s+{re.escape(alias)}\s*=|[&*]\s*\[[^\]]*\b{re.escape(alias)}\b", text)
        }
        or {None}
        for alias in alias_names
    }
    alias_targets = {alias: _alias_targets(code, alias) for alias in alias_names}
    lines = discovery.break_lines
    for position, line in enumerate(lines):
        # A statement can continue past its breakpoint line, up to the next breakpoint.
        following = lines[position + 1] if position + 1 < len(lines) else line + 1
        statement = " ".join(code_lines[line - 1 : max(line, following - 1)])
        block = model.block_for_line(line)
        if line in discovery.multi_location and block is not None:
            # A second location can sit inside another line's code (a range-for in a
            # lambda stops "on line 13" while running line 14), so any write in the
            # function may have happened since the previous stop.
            start, end = model.function_blocks[block]
            statement = " ".join(code_lines[start - 1 : end])
        # `cin >> x` with `for (auto &x : a)`, or `*p = 1`, writes a global under another name.
        # An alias only counts in the function declaring it: `place(int row)` is not `auto &row`.
        aliased = [
            alias_targets[alias]
            for alias, blocks in alias_blocks.items()
            if (None in blocks or block in blocks) and re.search(rf"(?<![\w.]){re.escape(alias)}\b", statement)
        ]
        # It writes what it was bound to (`Edge &e = edges[id]` → `edges`), or anything
        # when a call produced it.
        through_alias = {name for targets in aliased if targets is not None for name in targets}
        alias_to_all = any(targets is None for targets in aliased)
        # Only a statement that can stop inside user code before it finishes needs the
        # mark to survive those stops; elsewhere it would re-read a recursion's whole subtree.
        # Static initialisation (lines outside every function) runs in a frame above
        # `main`, so a mark made there would never clear.
        sticky = block is not None and (
            user_operators or bool(user_functions and re.search(rf"\b(?:{'|'.join(user_functions)})\b", statement))
        )
        marked = [
            flag
            for flag in cached
            if line in aliasing_lines
            or alias_to_all
            or flag.split("dirty_", 1)[1] in through_alias
            or _may_write(statement, flag.split("dirty_", 1)[1], flag.split("dirty_", 1)[1] in subscript_reads)
        ]
        if sticky:
            sticky_flags.update(marked)
        plan[line] = [command for flag in marked for command in _mark_dirty(flag, sticky)]
    stops = [(line, line) for line in discovery.break_lines]
    for key, line in [*stops, *discovery.returns.items()]:
        scope = discovery.scopes.get(key)
        if scope is None:
            continue
        visible: dict[str, ValueSpec] = {}
        for spec in model.vectors:
            if key != line:
                # Leaving: the function's own containers are destroyed, its parameters are not.
                kept = spec.parameter or (spec.kind in {"array", "matrix"} and spec.element != "string")
                if not kept or not spec.declaration_line <= line <= (spec.scope_end_line or line):
                    continue
            elif not spec.visible_at(line):
                continue
            if spec.name not in scope:
                continue
            current = visible.get(spec.name)
            if current is None or spec.declaration_line > current.declaration_line:
                visible[spec.name] = spec
        commands: list[str] = []
        for spec in visible.values():
            if spec in homes:
                commands.extend(_home_commands(homes.index(spec), spec.name))
            if spec.kind == "home":
                continue
            if _is_pointer(spec) or (spec.parameter and spec.reference):
                commands.extend(_length_commands(spec, [home.name for home in homes]))
            commands.extend(
                _value_commands(
                    VECTOR_MARKER,
                    spec,
                    cached=spec.name in local_cached,
                    sticky=f"$pv_ldirty_{spec.name}" in sticky_flags,
                )
            )
        for spec in discovery.global_specs:
            if spec.name not in scope and spec.visible_at(line):
                commands.extend(
                    _value_commands(GLOBAL_MARKER, spec, cached=spec.kind != "list", sticky=f"$pv_dirty_{spec.name}" in sticky_flags)
                )
        # Marking runs after extraction: the line itself executes after this stop.
        plan[key] = commands + plan.get(key, [])
    return plan


def _is_pointer(spec: ValueSpec) -> bool:
    """`int a[]`, `int *a`, `int g[][5]` parameters: only an address, without a length."""
    return spec.parameter and spec.kind in {"array", "matrix"}


def _home_commands(number: int, name: str | None) -> list[str]:
    """Record where the array `name` is, and at which stop it was last in scope."""
    return [
        f"set $pv_base_{number} = {f'(long long) &{name}' if name else 0}",
        f"set $pv_size_{number} = {f'(long long) sizeof({name})' if name else 0}",
        f"set $pv_seen_{number} = $pv_steps",
    ]


def _length_commands(spec: ValueSpec, homes: list[str]) -> list[str]:
    """Print the name of the array a pointer or reference stands for (`@home <parameter> <array>`),
    and set `$pv_rest` to the entries from a pointer to that array's end, 0 when it is none the
    trace has seen.
    A call that returned leaves its arrays' addresses to later ones, so the array seen last counts:
    the caller stopped right before this call."""
    name = spec.name
    return [
        "set $pv_rest = 0",
        "set $pv_last = -1",
        f"set $pv_at = (long long) {'&' if spec.reference else ''}{name}",
        *(
            command
            for number, home in enumerate(homes)
            for command in (
                f"if $pv_at >= $pv_base_{number} && $pv_at < $pv_base_{number} + $pv_size_{number} && $pv_seen_{number} > $pv_last",
                f"set $pv_last = $pv_seen_{number}",
                *([] if spec.reference else [f"set $pv_rest = ($pv_base_{number} + $pv_size_{number} - $pv_at) / (long long) sizeof(*{name})"]),
                f"echo {HOME_MARKER} {name} {home}\\n",
                "end",
            )
        ),
    ]


def _mark_dirty(flag: str, sticky: bool = True) -> list[str]:
    """Mark a cached value for re-reading until its statement has finished.

    `inv[n] = power(x)` stops inside `power` before the assignment: a read there must not
    clear the mark. `$pv_wsp_*` keeps the outermost marking frame's stack pointer, and a
    read clears the mark only from that frame or a shallower one (the stack grows down).
    """
    if not sticky:
        return [f"set {flag} = 1"]
    wsp = flag.replace("dirty_", "wsp_")
    return [
        f"set {flag} = 1",
        f"set {wsp} = {wsp} > (long long) $sp ? {wsp} : (long long) $sp",
    ]


def _clear_dirty(flag: str, sticky: bool = True) -> list[str]:
    if not sticky:
        return [f"set {flag} = 0"]
    wsp = flag.replace("dirty_", "wsp_")
    return [
        f"set {flag} = (long long) $sp < {wsp}",
        f"set {wsp} = {flag} ? {wsp} : 0",
    ]


# Calls and keywords whose parenthesised arguments are only read.
READ_ONLY_CALLS = frozenset({
    "if", "while", "for", "switch", "return", "max", "min", "abs", "llabs", "labs", "fabs",
    "__gcd", "gcd", "lcm", "sqrt", "sqrtl", "pow", "powl", "log", "log2", "printf", "puts",
    "putchar", "__builtin_popcount", "__builtin_popcountll", "__builtin_ctz", "__builtin_clz",
    "to_string", "",
})
# Members that only read their container (`a.size()`), unless the result is assigned to.
READ_ONLY_MEMBERS = frozenset({
    "size", "empty", "length", "count", "top", "front", "back", "find", "lower_bound", "upper_bound",
})
_SUBSCRIPTS = r"(?:\s*\[(?:[^\[\]]|\[(?:[^\[\]]|\[[^\[\]]*\])*\])*\])*"


INDEXED_KINDS = frozenset({"array", "matrix", "vector", "nested", "bits", "vector_array", "string", "deque"})


def _may_write(statement: str, name: str, subscript_reads: bool = True) -> bool:
    """Whether a statement can change `name`; reading it (`d[x][y] != -1`) cannot.

    Any occurrence that is not plainly read counts as a write: assignment, `++`/`--`,
    `cin >>`, `&name`, a member call other than a read-only one, or an argument of a
    call that could take it by reference (`swap(a[i], a[j])`, `sort(a, a + n)`).
    """
    for match in re.finditer(rf"(?<![\w.]){re.escape(name)}\b(?!\s*::)", statement):
        before = statement[: match.start()].rstrip()
        rest = statement[match.end():]
        subscripts = re.match(_SUBSCRIPTS, rest)
        after = rest[subscripts.end():].lstrip()
        if subscripts.group(0) and not subscript_reads:
            return True
        if re.match(r"(?:[-+*/%^|&]|<<|>>)?=(?!=)|\+\+|--", after):
            return True
        if before.endswith(("++", "--", "&", ">>")) and not before.endswith("&&"):
            return True
        # A declaration (`vector<int> d(n);`, `int a[5];`) creates the object.
        word = re.search(r"([A-Za-z_]\w*)$", before)
        if (before.endswith(">") and not before.endswith("->")) or (
            word and word.group(1) not in {"return", "else", "case", "do", "throw"}
        ):
            return True
        # `(d % 2 ? white : black).push_back(x)`: the group's result is written.
        if _enclosing_call(before) == "" and re.match(
            r"\s*(?:\.|->|\[|(?:[-+*/%^|&]|<<|>>)?=(?!=)|\+\+|--)", _after_group(after)
        ):
            return True
        member = re.match(r"(?:(?:\.|->)\s*\w+\s*)+", after)
        if member:
            tail = after[member.end():]
            last = re.findall(r"\w+", member.group(0))[-1]
            if tail.startswith("("):
                # A method call: only a few never change their object.
                if last not in READ_ONLY_MEMBERS or re.match(r"\([^()]*\)\s*(?:(?:[-+*/%^|&]|<<|>>)?=(?!=)|\+\+|--)", tail):
                    return True
            elif re.match(r"(?:[-+*/%^|&]|<<|>>)?=(?!=)|\+\+|--|\[", tail):
                # `e[i].cap -= 1`, `p.first++`, or a subscripted member.
                return True
            elif before.endswith(("(", ",")) and _enclosing_call(before) not in READ_ONLY_CALLS:
                return True
            continue
        if before.endswith(("(", ",")) and _enclosing_call(before) not in READ_ONLY_CALLS:
            return True
    return False


def _enclosing_call(before: str) -> str | None:
    """The function or keyword whose argument list is still open at the end of `before`."""
    depth = 0
    for position in range(len(before) - 1, -1, -1):
        character = before[position]
        if character == ")":
            depth += 1
        elif character == "(":
            if depth == 0:
                callee = re.search(r"([A-Za-z_]\w*)\s*$", before[:position])
                return callee.group(1) if callee else ""
            depth -= 1
    # A top-level comma: the next declarator of `vector<int> p(n), q(n);`.
    return None


def _after_group(rest: str) -> str:
    """The text after the parenthesis that closes the group `rest` starts inside."""
    depth = 0
    for position, character in enumerate(rest):
        if character == "(":
            depth += 1
        elif character == ")":
            if depth == 0:
                return rest[position + 1 :]
            depth -= 1
    return ""


ALIAS_SAFE_CALLS = frozenset({"begin", "end", "rbegin", "rend", "find", "lower_bound", "upper_bound", "back", "front", "top", "data", "at"})


def _alias_targets(code: str, alias: str) -> frozenset[str] | None:
    """Names an alias can point into: every expression it is bound or reassigned to.

    None (anything) when one of them calls a function, which could return any reference.
    """
    targets: set[str] = set()
    # `auto &[u, v] : edges` binds `u` through the whole bracket.
    pattern = rf"(?<![\w.]){re.escape(alias)}\s*(?:,[\w\s,]*)?(?:\]\s*)?(?:=(?!=)|:(?!:))([^;]*)"
    if not re.search(pattern, code):
        return None
    for match in re.finditer(pattern, code):
        expression = match.group(1)
        calls = set(re.findall(r"\b([A-Za-z_]\w*)\s*\(", expression))
        if calls - ALIAS_SAFE_CALLS - {"for", "if", "while"}:
            return None
        targets.update(re.findall(r"\b[A-Za-z_]\w*\b", expression))
    return frozenset(targets)


def _cacheable_local(spec: ValueSpec, code_lines: list[str], alias_names: set[str]) -> bool:
    # `cur->next = prev` changes what `head` reaches without naming it: lists are always read.
    if spec.parameter or spec.name in alias_names or spec.kind == "list":
        return False
    declaration = code_lines[spec.declaration_line - 1] if 0 < spec.declaration_line <= len(code_lines) else ""
    return not re.search(rf"[&*]\s*{re.escape(spec.name)}\b", declaration)


def _alias_variables(code: str) -> set[str]:
    """Names of non-const references, pointers, and iterators that may write into a global."""
    names: set[str] = set()
    # `auto &x : a`, `int &r = a[i]`, `auto &[u, v] : edges` (but not `const auto &x`).
    for match in re.finditer(r"(?:^|[;{}(])\s*(const\s+)?[\w:<>, ]*?&\s*(\[[^\]]*\]|[A-Za-z_]\w*)\s*[=:]", code, re.M):
        if match.group(1):
            continue
        names.update(re.findall(r"[A-Za-z_]\w*", match.group(2)))
    # `int *p = &a[2]`, `long long *row = grid[i]`.
    names.update(re.findall(r"\b(?:int|long|char|bool|double|float|short|unsigned|auto)\b[\w\s]*\*\s*([A-Za-z_]\w*)\s*=", code))
    # Iterators can write too: `auto it = v.begin(); *it = 3;`.
    names.update(re.findall(r"\bauto\s+([A-Za-z_]\w*)\s*=\s*[^;]*\b(?:begin|end|find|lower_bound|upper_bound)\s*\(", code))
    return names


def _aliasing_function_lines(code: str, model: SourceModel) -> set[int]:
    """Lines of functions taking an array, pointer, or reference parameter."""
    starts = {start: end for start, end in model.function_blocks}
    lines: set[int] = set()
    for match in re.finditer(r"\b[A-Za-z_]\w*\s*\(([^()]*)\)\s*(?:const\s*)?\{", code):
        if not re.search(r"[\[*&]", match.group(1)):
            continue
        brace_line = code.count("\n", 0, match.end() - 1) + 1
        if brace_line in starts:
            lines.update(range(brace_line, starts[brace_line] + 1))
    return lines


def _run_trace(
    debugger: str,
    executable_path: Path,
    break_lines: list[int],
    plan: dict[int, list[str]],
    repeat_addresses: dict[int, list[int]],
    max_steps: int,
    timeout_seconds: float,
    workdir: Path,
    creation_flags: int,
    capped_lines: Iterable[int] = (),
    returns: dict[int, tuple[int, str]] | None = None,
) -> tuple[str, str, bool]:
    capped_lines = set(capped_lines)
    returns = returns or {}
    # After a line is switched off, values may change between any two stops.
    reread = ["if $pv_capped", *plan.get(-1, []), "end"] if capped_lines and plan.get(-1) else []
    commands = [
        "set pagination off",
        "set confirm off",
        "set breakpoint pending off",
        # Breakpoints stay in the program between stops instead of being removed and put back
        # at every stop and every call GDB makes into it: a stop took 3.6 ms, now 1.6 ms.
        "set breakpoint always-inserted on",
        "set print thread-events off",
        "set print pretty off",
        f"set print elements {MAX_VALUE_ITEMS}",
        "set print repeats unlimited",
        "set print null-stop on",
        # Text that is not ASCII comes as octal bytes, which `_decode_c_string` reads as UTF-8;
        # in the system's code page GDB dropped characters.
        "set charset ASCII",
        "set width 0",
        "set $pv_steps = 0",
        "set $pv_capped = 0",
        *(f"set $pv_rep_{line} = 0" for line in repeat_addresses),
        *(f"set $pv_hits_{line} = 0" for line in sorted(capped_lines)),
        *plan.get(0, []),
    ]
    count_step = [
        "set $pv_steps = $pv_steps + 1",
        f"if $pv_steps > {max_steps}",
        f"echo {LIMIT_MARKER}\\n",
        "kill",
        "quit",
        "end",
    ]

    def read_frame(key: int) -> list[str]:
        """What every stop prints after its header (`plan[key]` reads the containers)."""
        return [
            f"echo {ARGS_MARKER}\\n",
            "info args",
            f"echo {LOCALS_MARKER}\\n",
            "info locals",
            *reread,
            *plan.get(key, []),
            f"echo {STACK_MARKER}\\n",
            *FRAME_ADDRESS_COMMANDS,
            f"backtrace {MAX_STACK_FRAMES}",
            f"echo {END_MARKER}\\n",
            "continue",
        ]

    leaving = {
        address: [
            *count_step,
            f"echo {BEGIN_MARKER}\\n",
            "frame",
            f"echo {RETURN_MARKER}value\\n",
            *_return_value_commands(return_type),
            f"echo \\n{VECTOR_END_MARKER}\\n",
            *read_frame(address),
        ]
        for address, (_, return_type) in returns.items()
    }
    # Breakpoints are numbered in the order this script creates them.
    number = 0
    for line in break_lines:
        number += 1
        first_number = number
        locations = [f"{CPP_FILENAME}:{line}"]
        repeats = [address for address in repeat_addresses.get(line, []) if address not in returns]
        first_repeat = number + 1
        locations += [f"*{address:#x}" for address in repeats]
        number += len(repeats)
        numbers = f"{first_number}-{number}" if number > first_number else str(first_number)
        for location in locations:
            repeat = location.startswith("*")
            capped = not repeat and line in capped_lines
            # A line inside a loop stops at most `MAX_LOOP_LINE_STOPS` times: its last stop
            # switches it off (with its one-line-loop stops), so a long loop finishes instead
            # of using up the time and step limits.
            cap = [
                f"if $pv_hits_{line} == {MAX_LOOP_LINE_STOPS}",
                f"disable {numbers}",
                "set $pv_capped = 1",
                f"echo {CAPPED_MARKER}\\n",
                "end",
            ] if capped else []
            stop = [
                *count_step,
                *(
                    [
                        f"set $pv_rep_{line} = $pv_rep_{line} + 1",
                        # Past the cap the rest of the loop runs without stopping, as before.
                        f"if $pv_rep_{line} >= {MAX_REPEAT_STOPS}",
                        f"disable {first_repeat}-{first_repeat + len(repeats) - 1}",
                        "end",
                    ]
                    if repeat
                    else []
                ),
                *([f"set $pv_hits_{line} = $pv_hits_{line} + 1"] if capped else []),
                f"echo {BEGIN_MARKER}\\n",
                *([f"echo {REPEAT_MARKER}\\n"] if repeat else []),
                *cap,
                "frame",
                *read_frame(line),
            ]
            for address, (closing_line, _) in returns.items():
                if closing_line == line and not repeat:
                    # This breakpoint can also sit where a call leaves (the `};` of a lambda),
                    # and GDB runs the commands of only one breakpoint per stop: this one.
                    stop = [f"if $pc == {address:#x}", *leaving[address], "else", *stop, "end"]
            commands.extend([f"break {location}", "commands", "silent", *stop, "end"])
    for address, stop in leaving.items():
        commands.extend([f"break *{address:#x}", "commands", "silent", *stop, "end"])
    commands.append("run < input.txt")
    script_path = workdir / "trace.gdb"
    script_path.write_text("\n".join(commands) + "\n", encoding="utf-8")
    try:
        completed = subprocess.run(
            [debugger, "-q", "-batch", *PLAIN_VALUES, "-x", script_path.name, executable_path.name],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            cwd=workdir,
            creationflags=creation_flags,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        return (
            _decode_timeout_output(error.stdout),
            _decode_timeout_output(error.stderr),
            True,
        )
    return completed.stdout, completed.stderr, False


def _decode_timeout_output(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _value_commands(marker: str, spec: ValueSpec, cached: bool = False, sticky: bool = True) -> list[str]:
    name = spec.name
    commands: list[str] = []
    if spec.kind == "vector":
        commands.extend(_sequence_commands(name, MAX_VALUE_ITEMS))
    elif spec.kind == "bits":
        commands.extend(_bits_commands(name, MAX_VALUE_ITEMS))
    elif spec.kind == "nested":
        commands.extend(
            _table_commands(
                f"{name}._M_impl._M_start",
                f"{name}._M_impl._M_finish - {name}._M_impl._M_start",
                spec,
            )
        )
    elif spec.kind == "vector_array":
        commands.extend(
            _table_commands(f"&{name}[0]", f"sizeof({name}) / sizeof({name}[0])", spec)
        )
    elif spec.kind == "string":
        commands.append(f"output (const char *) {name}._M_dataplus._M_p")
    elif _is_pointer(spec):
        # Nothing printed: the pointer itself, from `info args`, stays the value.
        read = _native_array_commands if spec.kind == "array" else _native_matrix_commands
        commands.extend(["if $pv_rest > 0", *read(name, spec, "$pv_rest"), "end"])
    elif spec.kind == "array":
        commands.extend(_native_array_commands(name, spec, f"sizeof({name}) / sizeof({name}[0])"))
    elif spec.kind == "matrix":
        commands.extend(_native_matrix_commands(name, spec, f"sizeof({name}) / sizeof(*{name})"))
    elif spec.kind in {"deque", "queue", "stack"}:
        storage = name if spec.kind == "deque" else f"{name}.c"
        commands.extend(_deque_commands(storage, spec.kind, MAX_VALUE_ITEMS))
    elif spec.kind in TREE_KINDS:
        commands.extend(_tree_commands(name, spec.kind, spec.row_type.split("|"), MAX_VALUE_ITEMS))
    elif spec.kind == "priority_queue":
        commands.extend([f"echo {HEAP_MARKER}\\n", *_sequence_commands(f"{name}.c", MAX_VALUE_ITEMS)])
    elif spec.kind == "list":
        commands.extend(_list_commands(name, spec.element))
    else:
        commands.append(f"output {name}")
    if cached and marker == VECTOR_MARKER:
        address = f"(long long) &{name}"
        commands = [
            f"if $pv_ldirty_{name} || $pv_laddr_{name} != {address}",
            *commands,
            *_clear_dirty(f"$pv_ldirty_{name}", sticky),
            f"set $pv_laddr_{name} = {address}",
            "else",
            f"echo {SAME_VALUE}",
            "end",
        ]
    elif cached:
        commands = [
            f"if $pv_dirty_{name}",
            *commands,
            *_clear_dirty(f"$pv_dirty_{name}", sticky),
            "else",
            f"echo {SAME_VALUE}",
            "end",
        ]
    return [f"echo {marker}{name}\\n", *commands, f"echo \\n{VECTOR_END_MARKER}\\n"]


def _native_array_commands(name: str, spec: ValueSpec, total: str) -> list[str]:
    # Print a bounded slice: `output name` would load the whole array, and GDB
    # refuses values larger than max-value-size (64 KiB) with a fatal error.
    commands = [
        f"set $pv_total = {total}",
        f"set $pv_len = $pv_total > {MAX_VALUE_ITEMS} ? {MAX_VALUE_ITEMS} : $pv_total",
        f"output *&{name}[0]@$pv_len",
    ]
    # Strings hold pointers, so their bytes say nothing about an unwritten tail.
    if spec.element not in {"text", "string"}:
        commands.extend(
            [
                f"if $pv_total > {MAX_VALUE_ITEMS}",
                "echo ...",
                "end",
                # Contest code declares arrays far larger than the input (`dis[100005]`).
                # A native helper from the prelude finds the last nonzero byte, so the UI
                # can say the unread rest is all zero without GDB reading every element.
                f"if $pv_total > {MAX_VALUE_ITEMS}",
                f"set $pv_used = pvdbg_used_bytes((const unsigned char *) &{name}[0], $pv_total * sizeof({name}[0]))",
                f'printf "\\n{TAIL_MARKER} %d %d", ($pv_used + sizeof({name}[0]) - 1) / sizeof({name}[0]), $pv_total',
                "end",
            ]
        )
    return commands


def _tree_commands(name: str, kind: str, types: list[str], limit: int) -> list[str]:
    """Print a libstdc++ set/map as `@<kind> <size>` and one element per line, in order.

    Walks the red-black tree like `_Rb_tree_increment`: the value sits right after the
    node header (`sizeof(*$pv_n)`), read through a cast to the declared element type.
    """
    address = "(char *) $pv_n + sizeof(*$pv_n)"
    element = _typed_output(f"pair<{types[0]},{types[1]}>", address) if len(types) == 2 else _typed_output(types[0], address)
    return [
        f"set $pv_total = {name}._M_t._M_impl._M_node_count",
        f'printf "@{kind} %d", $pv_total',
        f"set $pv_left = $pv_total > {limit} ? {limit} : $pv_total",
        f"set $pv_n = {name}._M_t._M_impl._M_header._M_left",
        "while $pv_left > 0",
        "echo \\n",
        *element,
        "if $pv_n->_M_right != 0",
        "set $pv_n = $pv_n->_M_right",
        "while $pv_n->_M_left != 0",
        "set $pv_n = $pv_n->_M_left",
        "end",
        "else",
        "set $pv_y = $pv_n->_M_parent",
        "while $pv_n == $pv_y->_M_right",
        "set $pv_n = $pv_y",
        "set $pv_y = $pv_y->_M_parent",
        "end",
        "if $pv_n->_M_right != $pv_y",
        "set $pv_n = $pv_y",
        "end",
        "end",
        "set $pv_left = $pv_left - 1",
        "end",
    ]


def _list_commands(name: str, node_type: str) -> list[str]:
    """Print `@list <count> <address> <type> <1 when the last one links to a freed node>` and then
    `<address> {fields}` for each node `name` reaches along `next`; `pvdbg_chain` counts only
    nodes that are safe to read."""
    return [
        f"set $pv_lc = pvdbg_chain((const char *) {name}, (unsigned long long) &(({node_type} *) 0)->next, sizeof({node_type}), {MAX_VALUE_ITEMS})",
        f'printf "{LIST_MARKER} %d %llu {node_type} %d", $pv_lc, (unsigned long long) {name}, pvdbg_freed',
        f"set $pv_lp = {name}",
        "while $pv_lc > 0",
        'printf "\\n%llu ", (unsigned long long) $pv_lp',
        "output *$pv_lp",
        "set $pv_lp = $pv_lp->next",
        "set $pv_lc = $pv_lc - 1",
        "end",
    ]


def _serialize_list(value: str) -> dict[str, Any]:
    """Nodes printed by `_list_commands` as nested node dicts keyed by address, so one node seen
    from `head` and from `cur` is one object; a `next` back into the chain is a reference."""
    header, *lines = value.split("\n")
    _, count_text, address_text, node_type, *freed = header.split()
    count, address = int(count_text), int(address_text)
    if not count:
        if not address:
            return {"type": "none", "value": None}
        return dict(FREED_NODE) if freed == ["1"] else {"type": "object", "class_name": "C++ value", "value": hex(address)}
    nodes: list[dict[str, Any]] = []
    for line in lines[:count]:
        node_address, _, fields = line.strip().partition(" ")
        if any(node["object_id"] == int(node_address) for node in nodes):
            break  # a cycle that misses the first node (3 → 2 → 1 → 2): the link back is a reference
        node = _serialize_cpp_value(fields, f"@{node_address}")
        if node.get("type") != "dict":
            break
        nodes.append({**node, "class_name": node_type, "object_id": int(node_address)})
    addresses = {node["object_id"] for node in nodes}
    following = None
    for node in reversed(nodes):
        entries = []
        for entry in node["entries"]:
            if entry["key"].get("value") == "next":
                link = entry["value"]
                target = re.search(r"0x[0-9a-fA-F]+", str(link.get("value", "")))
                if link.get("type") == "none":
                    pass
                elif following is not None:
                    link = following
                elif target and int(target.group(0), 16) in addresses:
                    link = {"type": "reference", "object_id": int(target.group(0), 16)}
                elif freed == ["1"]:
                    link = dict(FREED_NODE)
                else:
                    # Not read: past the node limit, or unreadable memory.
                    link = {"type": "object", "class_name": "C++ value", "value": link.get("value", "")}
                entry = {**entry, "value": link}
            entries.append(entry)
        following = {**node, "entries": entries}
    return following or {"type": "object", "class_name": "C++ value", "value": hex(address)}


def _typed_output(type_text: str, address: str) -> list[str]:
    """GDB commands printing the value of `type_text` stored at `address` (a char pointer)."""
    if type_text.startswith("pair<"):
        first, second = (_normalize_type(part) for part in template_arguments(type_text)[:2])
        first_pointer, first_size, _ = _cast_layout(first)
        second_pointer, _, second_align = _cast_layout(second)
        # `second` starts at the first multiple of its alignment after `first`.
        offset = f"((({first_size}) + ({second_align}) - 1) / ({second_align})) * ({second_align})"
        return [
            "echo {first = ",
            f"output *({first_pointer}) ({address})",
            "echo , second = ",
            f"output *({second_pointer}) ({address} + {offset})",
            "echo }",
        ]
    return [f"output *({_cast_layout(type_text)[0]}) ({address})"]


def _cast_layout(type_text: str) -> tuple[str, str, str]:
    """(pointer type, size, alignment) GDB expressions for a builtin or `std::array` type.

    `std::array<int,4>` is a plain `int[4]`: read through `int (*)[4]`, aligned like an int.
    """
    array = fixed_array_type(type_text)
    if array is not None:
        element, count = array
        return f"{element} (*)[{count}]", f"sizeof({element}) * {count}", f"sizeof({element})"
    return f"{type_text} *", f"sizeof({type_text})", f"sizeof({type_text})"


def _deque_commands(expression: str, label: str, limit: int) -> list[str]:
    """Print a libstdc++ deque as `@<label> <size>` and one `{values}` line per buffer.

    A deque stores its elements in fixed-size buffers; `_M_node` points into the map
    of buffer pointers, and the start/finish iterators bound the used part.
    """
    return [
        f"set $pv_s = {expression}._M_impl._M_start",
        f"set $pv_f = {expression}._M_impl._M_finish",
        "set $pv_buf = $pv_s._M_last - $pv_s._M_first",
        "set $pv_total = ($pv_f._M_node - $pv_s._M_node - 1) * $pv_buf"
        " + ($pv_f._M_cur - $pv_f._M_first) + ($pv_s._M_last - $pv_s._M_cur)",
        f'printf "@{label} %d", $pv_total',
        f"set $pv_left = $pv_total > {limit} ? {limit} : $pv_total",
        "set $pv_node = $pv_s._M_node",
        "set $pv_p = $pv_s._M_cur",
        "while $pv_left > 0",
        "set $pv_n = *$pv_node + $pv_buf - $pv_p",
        "set $pv_n = $pv_n > $pv_left ? $pv_left : $pv_n",
        "echo \\n",
        "output *$pv_p@$pv_n",
        "set $pv_left = $pv_left - $pv_n",
        "set $pv_node = $pv_node + 1",
        "set $pv_p = *$pv_node",
        "end",
    ]


def _native_matrix_commands(name: str, spec: ValueSpec, rows: str) -> list[str]:
    # Character rows are printed as codes (`output/d`), not C strings: a 1-indexed grid
    # leaves a[i][0] == '\0', and string printing would stop there and show every row empty.
    # GDB loads a whole row for `name[0]` or `name[row][0]` (even inside sizeof), and a
    # row of `int sp[18][200005]` exceeds max-value-size, which aborts the stop. Rows are
    # therefore reached by pointer arithmetic from &name[0][0], which reads nothing.
    text = spec.element == "text"
    return [
        f"set $pv_rows_total = {rows}",
        f"set $pv_rows = $pv_rows_total > {MAX_TABLE_ROWS} ? {MAX_TABLE_ROWS} : $pv_rows_total",
        f"set $pv_total = &{name}[1][0] - &{name}[0][0]",
        f"set $pv_len = $pv_total > {MAX_TABLE_COLUMNS} ? {MAX_TABLE_COLUMNS} : $pv_total",
        f'printf "{CHAR_TABLE_MARKER if text else TABLE_MARKER} %d\\n", $pv_rows_total',
        "set $pv_row = 0",
        "while $pv_row < $pv_rows",
        'printf "%d %d ", $pv_row, $pv_total',
        f"output{'/d' if text else ''} *(&{name}[0][0] + $pv_row * $pv_total)@$pv_len",
        "echo \\n",
        "set $pv_row = $pv_row + 1",
        "end",
    ]



def _sequence_commands(expression: str, limit: int) -> list[str]:
    """Print a std::vector as `{a, b}`, followed by `...@<size>` when clipped."""
    return _range_commands(f"{expression}._M_impl._M_start", f"{expression}._M_impl._M_finish", limit)


def _range_commands(start: str, finish: str, limit: int) -> list[str]:
    return [
        f"set $pv_total = {finish} - {start}",
        f"set $pv_len = $pv_total > {limit} ? {limit} : $pv_total",
        "if $pv_len > 0",
        f"output *{start}@$pv_len",
        "else",
        "echo {}",
        "end",
        f"if $pv_total > {limit}",
        'printf "...@%d", $pv_total',
        "end",
    ]


def _bits_commands(expression: str, limit: int) -> list[str]:
    """Print std::vector<bool> as `@bits <size> <word bits> {words}`."""
    start = f"{expression}._M_impl._M_start._M_p"
    finish = f"{expression}._M_impl._M_finish"
    return [
        f"set $pv_w = (long) (sizeof(*{start}) * 8)",
        f"set $pv_total = ({finish}._M_p - {start}) * $pv_w + {finish}._M_offset",
        f"set $pv_len = $pv_total > {limit} ? {limit} : $pv_total",
        "set $pv_words = ($pv_len + $pv_w - 1) / $pv_w",
        'printf "@bits %d %d ", $pv_total, $pv_w',
        "if $pv_words > 0",
        f"output *{start}@$pv_words",
        "else",
        "echo {}",
        "end",
    ]


def _table_commands(first_row: str, row_count: str, spec: ValueSpec) -> list[str]:
    """Print rows of vectors sparsely: `@rows <count>` then `<row> <size> {values}` lines."""
    commands = [
        f"set $pv_rows_total = {row_count}",
        f"set $pv_rows = $pv_rows_total > {MAX_TABLE_ROWS} ? {MAX_TABLE_ROWS} : $pv_rows_total",
        'printf "@rows %d\\n", $pv_rows_total',
        "set $pv_row = 0",
    ]
    if spec.element == "bits":
        # std::vector<bool> is five pointer-sized words in libstdc++:
        # {start._M_p, start._M_offset, finish._M_p, finish._M_offset, end_of_storage}.
        # The offsets are 32-bit, so the low half of their word holds the value.
        # Row headers are fetched with one read instead of member lookups per row.
        commands.extend(
            [
                "set $pv_w = (long) (sizeof(unsigned long) * 8)",
                "if $pv_rows > 0",
                f"set $pv_hdr = *(char **) ({first_row}) @ (5 * $pv_rows)",
                "end",
                "while $pv_row < $pv_rows",
                "set $pv_bits = (unsigned long *) $pv_hdr[5 * $pv_row]",
                "set $pv_total = ((unsigned long *) $pv_hdr[5 * $pv_row + 2] - $pv_bits) * $pv_w"
                " + (unsigned int) (long long) $pv_hdr[5 * $pv_row + 3]",
                f"set $pv_len = $pv_total > {MAX_TABLE_COLUMNS} ? {MAX_TABLE_COLUMNS} : $pv_total",
                "set $pv_words = ($pv_len + $pv_w - 1) / $pv_w",
                "if $pv_words > 0",
                'printf "%d @bits %d %d ", $pv_row, $pv_total, $pv_w',
                "output *$pv_bits@$pv_words",
                "echo \\n",
                "end",
                "set $pv_row = $pv_row + 1",
                "end",
            ]
        )
        return commands

    print_row = [
        f"set $pv_len = $pv_total > {MAX_TABLE_COLUMNS} ? {MAX_TABLE_COLUMNS} : $pv_total",
        'printf "%d %d ", $pv_row, $pv_total',
        "output *$pv_s@$pv_len",
        "echo \\n",
    ]
    if spec.row_type:
        # Raw libstdc++ layout: each vector is {start, finish, end_of_storage}.
        # Reading every row header with one memory access and skipping empty
        # rows keeps sparse adjacency arrays cheap at every step.
        header = "$pv_hdr[3 * $pv_row]"
        commands.extend(
            [
                "if $pv_rows > 0",
                f"set $pv_hdr = *(char **) ({first_row}) @ (3 * $pv_rows)",
                "end",
                "while $pv_row < $pv_rows",
                f"if {header} < $pv_hdr[3 * $pv_row + 1]",
                f"set $pv_s = ({spec.row_type} *) {header}",
                f"set $pv_total = ({spec.row_type} *) $pv_hdr[3 * $pv_row + 1] - $pv_s",
                *print_row,
                "end",
                "set $pv_row = $pv_row + 1",
                "end",
            ]
        )
        return commands
    commands.extend(
        [
            f"set $pv_rp = {first_row}",
            "while $pv_row < $pv_rows",
            "set $pv_s = $pv_rp[$pv_row]._M_impl._M_start",
            "set $pv_total = $pv_rp[$pv_row]._M_impl._M_finish - $pv_s",
            "if $pv_total > 0",
            *print_row,
            "end",
            "set $pv_row = $pv_row + 1",
            "end",
        ]
    )
    return commands


def _parse_trace(
    output: str,
    model: SourceModel,
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Return steps, program stdout, and the line of an unfinished block, if any."""
    block_pattern = re.compile(
        rf"{BEGIN_MARKER}\r?\n(.*?){END_MARKER}\r?\n?",
        re.DOTALL,
    )
    matches = list(block_pattern.finditer(output))
    steps: list[dict[str, Any]] = []
    captured_stdout = ""
    previous_end: int | None = None
    last_globals: dict[str, str] = {}
    parsed_values: dict[tuple[str, str], dict[str, Any]] = {}
    # (address, depth) of every call on the stack, outermost first.
    live: list[tuple[int, int]] = []
    # The locals last shown at each depth.
    shown_locals: dict[int, dict[str, Any]] = {}

    for match in matches:
        if previous_end is not None:
            captured_stdout += _clean_program_output(output[previous_end : match.start()])
        step = _parse_step_block(
            match.group(1), len(steps), captured_stdout, model, last_globals, parsed_values
        )
        if step is not None:
            _place_in_stack(step, live, steps[-1]["stack"] if steps else [])
        if step is not None and step.pop("repeat", False) and steps and _same_stop(steps[-1], step):
            # A one-line loop's jump to its condition, or its body right after the
            # condition held: nothing changed since the stop before.
            step = None
        if step is not None:
            if step["event"] == "return":
                step["locals"] = _locals_when_leaving(step["locals"], shown_locals.get(step["depth"], {}))
            shown_locals[step["depth"]] = step["locals"]
            steps.append(step)
        previous_end = match.end()

    tail = output[previous_end:] if previous_end is not None else output
    incomplete_line: int | None = None
    partial = tail.find(BEGIN_MARKER)
    if partial >= 0:
        location = re.search(
            rf"#0\s+[^\n]*?at\s+{re.escape(CPP_FILENAME)}:(\d+)",
            tail[partial:],
        )
        incomplete_line = int(location.group(1)) if location else 0
        tail = tail[:partial]
    captured_stdout += _clean_program_output(tail)
    return steps, captured_stdout, incomplete_line


def _place_in_stack(step: dict[str, Any], live: list[tuple[int, int]], previous_stack: list[dict[str, Any]]) -> None:
    """Set the step's `depth`, and add the outermost frame to a stack too deep to be listed whole.

    A recursion deeper than `MAX_STACK_FRAMES` (six calls through a `std::function`, which puts
    four library frames between two calls) hides `main` and how deep the stop is. The calls above
    the listed ones had stops of their own, and the stack grows down: those still running are the
    ones with a higher address.
    """
    address, whole = step.pop("frame_address"), step.pop("whole_stack")
    frames = step["stack"]
    depth = len(frames)
    if address is not None:
        while live and live[-1][0] < address:
            live.pop()
        if live and not whole:
            # shortcut: a caller the trace never stopped in (all its lines switched off by
            # `MAX_LOOP_LINE_STOPS`) is not counted; match the listed frames too if that shows up.
            depth = max(depth, live[-1][1] + (live[-1][0] != address))
        if live and live[-1][0] == address:
            live.pop()
        live.append((address, depth))
    step["depth"] = depth
    if depth > len(frames):
        step["stack"] = [*previous_stack[:1], *frames]


def _locals_when_leaving(values: dict[str, Any], last_shown: dict[str, Any]) -> dict[str, Any]:
    """The locals of a call that is returning: only those its last line could see.

    An early `return` leaves later locals unset, and containers are already destroyed: GDB then
    prints raw memory for both.
    """
    return {
        name: value
        for name, value in values.items()
        if name in last_shown and last_shown[name].get("type") == value.get("type")
    }


def _same_stop(earlier: dict[str, Any], later: dict[str, Any]) -> bool:
    return all(
        earlier.get(key) == later.get(key)
        for key in ("function", "line", "locals", "globals", "stdout", "stack", "depth")
    )


def _parse_step_block(
    block: str,
    index: int,
    stdout: str,
    model: SourceModel,
    last_globals: dict[str, str] | None = None,
    parsed_values: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    if ARGS_MARKER not in block or LOCALS_MARKER not in block or STACK_MARKER not in block:
        return None
    header, remainder = block.split(ARGS_MARKER, 1)
    args_text, remainder = remainder.split(LOCALS_MARKER, 1)
    locals_text, stack_text = remainder.split(STACK_MARKER, 1)
    frame_match = re.search(
        rf"#0\s+(?:0x[0-9a-f]+\s+in\s+)?(.+?)\s*\([^\n]*\)\s+at\s+{re.escape(CPP_FILENAME)}:(\d+)",
        header,
        re.IGNORECASE,
    )
    if not frame_match:
        return None
    line = int(frame_match.group(2))
    function_name = _frame_name(frame_match.group(0), frame_match.group(1).strip(), line, model)
    stack = _parse_stack(stack_text, model)
    if _LIBRARY_DESTRUCTOR.match(function_name) and stack:
        function_name, line = str(stack[-1]["function"]), int(stack[-1]["line"])
    # An extra stop inside a one-line loop comes after the line's own declarations ran
    # (`for(int i = 0; ...)`), so its `i` is real, not garbage.
    repeat = REPEAT_MARKER in header
    capped = CAPPED_MARKER in header

    extracted_locals = _parse_marked_values(locals_text, VECTOR_MARKER)
    extracted_globals = _parse_marked_values(locals_text, GLOBAL_MARKER)
    if last_globals is not None:
        for name, value in list(extracted_globals.items()):
            if value == SAME_VALUE:
                if name in last_globals:
                    extracted_globals[name] = last_globals[name]
                else:
                    del extracted_globals[name]
        last_globals.update(extracted_globals)
        # Cached locals share the dict under a prefix no C++ name can have.
        for name, value in list(extracted_locals.items()):
            if value == SAME_VALUE:
                if f"local:{name}" in last_globals:
                    extracted_locals[name] = last_globals[f"local:{name}"]
                else:
                    del extracted_locals[name]
            else:
                last_globals[f"local:{name}"] = value
    # Static initialisation is not shown, but a global it read is cached from then on.
    if COMPILER_GENERATED_FUNCTION.match(function_name):
        return None
    plain_locals_text = re.sub(
        rf"(?:{VECTOR_MARKER}|{GLOBAL_MARKER}).*?{VECTOR_END_MARKER}",
        "",
        locals_text,
        flags=re.DOTALL,
    )
    arguments = _parse_variables(args_text)
    leaving = RETURN_MARKER in header
    local_values = {
        name: value
        for name, value in _parse_variables(plain_locals_text).items()
        # A returning function's own strings are already destroyed.
        if not (leaving and "string" in expand_aliases(model.declared_type(name, line) or "", model.aliases))
        and (
            (repeat and name in model.line_declarations.get(line, ()))
            or (_declared_before(model, name, line) and name not in model.line_declarations.get(line, ()))
        )
    }
    variables = {**arguments, **local_values, **extracted_locals}
    # Containers mostly repeat unchanged between stops; parsing a table again is the slow part.
    cache = parsed_values if parsed_values is not None else {}
    serialized = {}
    for name, value in variables.items():
        if name == "this":
            continue
        path = f"{function_name}:{name}"
        if name not in extracted_locals:
            serialized[name] = _serialize_cpp_value(value, path)
            continue
        if (path, value) not in cache:
            cache[(path, value)] = _serialize_cpp_value(value, path)
        serialized[name] = cache[(path, value)]
    globals_ = {}
    for name, value in extracted_globals.items():
        if name in serialized:
            continue
        if (name, value) not in cache:
            cache[(name, value)] = _serialize_cpp_value(value, f"::{name}")
        globals_[name] = cache[(name, value)]
    # Single values carry the type their declaration spells (`long long`, `string`): the
    # serialized kind alone (`int`, `str`) would name the wrong C++ type.
    for scope, is_global in ((serialized, False), (globals_, True)):
        for name, value in scope.items():
            if value.get("type") in {"int", "float", "bool", "str", "none"}:
                declared = model.declared_type(name, line, is_global)
                if declared:
                    scope[name] = {**value, "c_type": declared}
    # `int arr[]` pointing into `nums` of a caller: the same array under two names.
    homes: dict[str, str] = {}
    for parameter, home in dict(re.findall(rf"^{HOME_MARKER} (\w+) (\w+)", locals_text, re.MULTILINE)).items():
        if home != parameter:
            homes.setdefault(home, parameter)
    returned = _parse_marked_values(header, RETURN_MARKER).get("value")
    address = re.match(r"\s*(-?\d+)\s", stack_text)
    return {
        "step": index,
        "event": "return" if leaving else "line",
        # A `string` prints in double quotes, a `char` in single ones: `"c"` and `'c'` are both kind str.
        **({"return_value": {**_serialize_cpp_value(returned, "return"), **({"c_type": "string"} if re.match(r'(?:0x[0-9a-f]+ )?"', returned) else {})}} if returned else {}),
        "filename": "<user_code.cpp>",
        "function": function_name,
        "line": line,
        "locals": serialized,
        "globals": globals_,
        "stack": stack,
        "frame_address": int(address.group(1)) if address else None,
        "whole_stack": len(re.findall(r"^#\d", stack_text, re.MULTILINE)) < MAX_STACK_FRAMES,
        "stdout": stdout,
        **({"homes": homes} if homes else {}),
        **({"repeat": True} if repeat else {}),
        **({"capped": True} if capped else {}),
    }


def _declared_before(model: SourceModel, name: str, line: int) -> bool:
    """Hide GDB locals whose declaration has not executed yet at this line."""
    block = model.block_for_line(line)
    if block is None:
        return True
    first_use = model.first_uses.get(block, {}).get(name)
    return first_use is None or first_use < line


def _parse_variables(text: str) -> dict[str, str]:
    variables: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z_]\w*)\s*=\s*(.*)$", line.strip())
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip()
        if name.startswith("__") or value.startswith(UNREADABLE_VALUES):
            continue
        # `info locals` lists the innermost declaration first when names are shadowed.
        variables.setdefault(name, value)
    return variables


def _parse_marked_values(text: str, marker: str) -> dict[str, str]:
    pattern = re.compile(
        rf"{marker}([A-Za-z_]\w*)\r?\n(.*?){VECTOR_END_MARKER}",
        re.DOTALL,
    )
    return {
        name: value.strip()
        for name, value in pattern.findall(text)
        if value.strip()
    }


def _frame_name(frame_text: str, name: str, line: int, model: SourceModel | None) -> str:
    """A function's name, or for a lambda the variable that holds it (`dfs`).

    GDB names a lambda's frame `operator() (__closure=0x…, x=1)`, or for a generic lambda
    `operator()<solve()::<lambda(auto:23, int)> >(…) const (__closure=0x…, …)`; only a
    lambda's call operator takes the `__closure` argument (a struct's takes `this`).
    """
    if "__closure=" in frame_text:
        return model.lambda_name(line) if model is not None else "lambda"
    return name


# Newer GCC inlines `std::allocator<char>::~allocator()` where a function with a `string` ends, and
# GDB then lists it as a call of its own, on the user's line.
_LIBRARY_DESTRUCTOR = re.compile(r"(?:std|__gnu_cxx)::.*::~")


def _parse_stack(text: str, model: SourceModel | None = None) -> list[dict[str, str | int]]:
    frames: list[dict[str, str | int]] = []
    # `args` keeps GDB's argument text so the recursion tree can label calls and tell
    # sibling calls at the same depth apart.
    pattern = re.compile(
        rf"^#\d+\s+(?:(0x[0-9a-f]+)\s+in\s+)?(.+?)\s*\((.*)\)[^\n]*?\s+at\s+{re.escape(CPP_FILENAME)}:(\d+)",
        re.IGNORECASE,
    )
    for line in text.splitlines():
        match = pattern.search(line.strip())
        if match and not _LIBRARY_DESTRUCTOR.match(match.group(2)):
            frame: dict[str, str | int] = {
                "function": _frame_name(line, match.group(2).strip(), int(match.group(4)), model),
                "line": int(match.group(4)),
                "args": match.group(3).strip(),
            }
            # A caller's return address: which call made the frame below (`f(n - 1)` or `f(n - 2)`).
            # Not the stopped frame's: a `break *0x…` stop prints one, and `_same_stop` compares stacks.
            if match.group(1) and frames:
                frame["pc"] = match.group(1)
            frames.append(frame)
    frames.reverse()
    return frames


def _serialize_cpp_value(value: str, identity: str) -> dict[str, Any]:
    value, tail = _split_tail(value.strip())
    # References (parameters, structured bindings) print as `@0xADDRESS: value`.
    reference = re.match(r"@0x[0-9a-fA-F]+:\s*(.*)\Z", value, re.DOTALL)
    if reference:
        return _serialize_cpp_value(reference.group(1), identity)
    # A pointer into a named object prints as `0xADDRESS <d1+8>`: show what it points at.
    pointer = re.fullmatch(r"(?:\([^()]*\*\)\s*)?0x[0-9a-fA-F]+\s*<([^<>]+)>", value)
    if pointer:
        return {"type": "object", "class_name": "pointer", "value": f"→ {pointer.group(1)}"}
    if value.startswith(LIST_MARKER + " "):
        return _serialize_list(value)
    if value.startswith((TABLE_MARKER, CHAR_TABLE_MARKER)):
        return _serialize_table(value, identity)
    if value.startswith("@bits"):
        return _serialize_bits(value, identity, MAX_VALUE_ITEMS)
    tree = re.match(r"@(set|multiset|map|multimap)\s+(-?\d+)", value)
    if tree:
        return _serialize_tree(value, tree.group(1), int(tree.group(2)), identity)
    if value.startswith(HEAP_MARKER):
        heap = _serialize_cpp_value(value[len(HEAP_MARKER) :], identity)
        return {**heap, "class_name": "priority_queue"} if heap.get("type") == "list" else heap
    deque = re.match(r"@(deque|queue|stack)\s+(-?\d+)", value)
    if deque:
        return _serialize_deque(value, deque.group(1), int(deque.group(2)), identity)
    if value in {"true", "false"}:
        return {"type": "bool", "value": value == "true"}
    if value in {"nullptr", "NULL", "0x0"}:
        return {"type": "none", "value": None}
    if re.fullmatch(r"[-+]?\d+", value):
        return {"type": "int", "value": int(value)}
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\d*\.\d+)(?:[eE][-+]?\d+)?[fFlL]?", value):
        try:
            number = float(value.rstrip("fFlL"))
            # A long double can be past a double's range; JSON has no infinity.
            return {"type": "float", "value": number if math.isfinite(number) else str(number)}
        except ValueError:
            pass
    character = re.fullmatch(r"-?\d+\s+'((?:\\.|[^'\\])*)'", value)
    if character:
        return {"type": "str", "value": _decode_c_string(character.group(1))}
    if len(value) >= 3 and value[0] == "'" and value[-1] == "'":
        return {"type": "str", "value": _decode_c_string(value[1:-1])}
    if re.match(r"^\{(?:static npos = (?:\d+|<optimized out>), )?_M_dataplus = ", value):
        string_object = re.search(
            r"_M_p = 0x[0-9a-fA-F]+(?: <[^>]*>)? \"((?:\\.|[^\"\\])*)\"(\.\.\.)?",
            value,
        )
        if string_object:
            return _string_value(string_object.group(1), bool(string_object.group(2)))

    # `std::function<int(int)> fact = [&](int k) {...}`: the callable, not state.
    if value.startswith("{") and "<std::_Function_base> = " in value:
        return {"type": "function", "value": "function", "object_id": zlib.crc32(identity.encode("utf-8"))}
    truncated = False
    # A clipped vector ends `}...@80`: its real size.
    real_size = re.search(r"\}\.\.\.@(\d+)\Z", value)
    if value.startswith("{") and real_size:
        value = value[: real_size.start() + 1] + "..."
    if value.startswith("{") and value.endswith("}..."):
        value = value[:-3]
        truncated = True
    if value.startswith("{") and value.endswith("}"):
        inner = value[1:-1].strip()
        if inner.endswith("..."):
            inner = inner[:-3]
            truncated = True
        all_parts = _expand_cpp_repeats(_flatten_base_classes(_split_cpp_items(inner)))
        truncated = truncated or len(all_parts) > MAX_VALUE_ITEMS
        parts = all_parts[:MAX_VALUE_ITEMS]
        object_id = zlib.crc32(identity.encode("utf-8"))
        # std::array prints as its one member, `{_M_elems = {0, 2, 1, 0}}`: the plain array.
        elements = re.match(r"_M_elems\s*=\s*(.*)\Z", parts[0], re.DOTALL) if len(parts) == 1 else None
        if elements:
            return _serialize_cpp_value(elements.group(1), identity)
        if parts and re.match(r"_M_(?:node|current|cur)\s*=", parts[0]):
            # An iterator holds only a pointer into its container.
            return {"type": "object", "class_name": "iterator", "object_id": object_id, "value": "position in a container"}
        # pb_ds trees (`ordered_set`) print only empty policy base classes.
        if any(part.startswith("_M_") for part in parts) or (
            parts and all(part.startswith("<No data fields>") for part in parts)
        ):
            # Undecoded libstdc++ containers (unordered_map, ...) only expose
            # allocator pointers, which are noise in a teaching view.
            return _opaque_container(object_id)
        named = [re.match(r"^([A-Za-z_]\w*)\s*=\s*(.*)$", part, re.DOTALL) for part in parts]
        # A lambda is an object holding its captures, which GCC names `__n`, `__mp`
        # (`[&]` captures print as bare addresses): program structure, not state.
        if parts and all(match and match.group(1).startswith("__") for match in named):
            return {"type": "function", "value": "lambda", "object_id": object_id}
        if parts and all(named):
            entries = [
                {
                    "key": {"type": "str", "value": match.group(1)},
                    "value": _serialize_cpp_value(match.group(2), f"{identity}.{match.group(1)}"),
                }
                for match in named
                if match is not None
            ]
            # queue, stack, and priority_queue wrap their storage in a member `c`.
            if any(
                entry["key"]["value"] == "c" and entry["value"].get("class_name") == "STL container"
                for entry in entries
            ):
                return _opaque_container(object_id)
            # std::pair reads like a Python tuple: `(3, 1)`, and grid code treats it as a cell.
            if [entry["key"]["value"] for entry in entries] == ["first", "second"]:
                return {
                    "type": "tuple",
                    "object_id": object_id,
                    "items": [entry["value"] for entry in entries],
                }
            return {"type": "dict", "object_id": object_id, "entries": entries}
        items = [
            _serialize_cpp_value(item, f"{identity}[{position}]")
            for position, item in enumerate(parts)
        ]
        length, unread_zero = _zero_tail(tail, items)
        fill = trailing_fill(items, length, unread_zero) if not truncated or unread_zero else None
        return {
            "type": "list",
            "object_id": object_id,
            "items": items,
            **({"truncated": True} if truncated else {}),
            **({"length": length} if unread_zero else {"length": int(real_size.group(1))} if real_size else {}),
            **({"fill": fill} if fill else {}),
        }
    # A clipped `vector<char>` ends `"...@60`, its real size.
    string_match = re.search(r'"((?:\\.|[^"\\])*)"(\.\.\.(?:@\d+)?)?$', value)
    if string_match:
        return _string_value(string_match.group(1), bool(string_match.group(2)))
    return {
        "type": "object",
        "class_name": "C++ value",
        "object_id": zlib.crc32(identity.encode("utf-8")),
        "value": value[:1_000],
        **({"truncated": True} if len(value) > 1_000 else {}),
    }


def _split_tail(value: str) -> tuple[str, str]:
    """Separate the `@tail {...}` summary that follows a clipped native array."""
    parts = re.split(rf"\r?\n{TAIL_MARKER}\s*", value, maxsplit=1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""


def _zero_tail(tail: str, items: list[dict[str, Any]]) -> tuple[int, dict[str, Any] | None]:
    """Return the array length and its zero value when every unread element is zero.

    `tail` is `<used> <total>`: the element count up to the last nonzero byte.
    """
    match = re.fullmatch(r"(\d+)\s+(\d+)", tail)
    if not match or not items or int(match.group(1)) > len(items):
        return len(items), None
    zero = {"type": items[0]["type"], "value": False if items[0]["type"] == "bool" else 0}
    return (int(match.group(2)), zero) if is_zero(zero) else (len(items), None)


def _serialize_deque(value: str, label: str, total: int, identity: str) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for chunk in value.splitlines()[1:]:
        chunk = chunk.strip()
        if chunk.startswith("{") and chunk.endswith("}"):
            for item in _split_cpp_items(chunk[1:-1]):
                items.append(_serialize_cpp_value(item, f"{identity}[{len(items)}]"))
        elif chunk.startswith('"') and chunk.endswith('"'):
            # A buffer of characters prints as one C string: `"(["`.
            items.extend({"type": "str", "value": character} for character in _decode_c_string(chunk[1:-1]))
    items = items[:MAX_VALUE_ITEMS]
    return {
        "type": "list",
        "class_name": label,
        "object_id": zlib.crc32(identity.encode("utf-8")),
        "items": items,
        **({"truncated": True} if max(total, 0) > len(items) else {}),
    }


def _serialize_tree(value: str, kind: str, total: int, identity: str) -> dict[str, Any]:
    lines = [line.strip() for line in value.splitlines()[1:] if line.strip()][:MAX_VALUE_ITEMS]
    items = [_serialize_cpp_value(line, f"{identity}[{position}]") for position, line in enumerate(lines)]
    clipped = {"truncated": True} if max(total, 0) > len(items) else {}
    object_id = zlib.crc32(identity.encode("utf-8"))
    if kind in {"map", "multimap"}:
        entries = [
            {"key": item["items"][0], "value": item["items"][1]}
            for item in items
            if item.get("type") == "tuple" and len(item.get("items", [])) == 2
        ]
        return {"type": "dict", "class_name": kind, "object_id": object_id, "entries": entries, **clipped}
    return {"type": "list", "class_name": kind, "object_id": object_id, "items": items, **clipped}


def _opaque_container(object_id: int) -> dict[str, Any]:
    return {
        "type": "object",
        "class_name": "STL container",
        "object_id": object_id,
        "value": "contents not decoded",
    }


def _string_value(body: str, truncated: bool) -> dict[str, Any]:
    return {
        "type": "str",
        "value": _decode_c_string(body),
        **({"truncated": True} if truncated else {}),
    }


def _decode_c_string(body: str) -> str:
    escapes = {
        "n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, "e": 27,
        "\\": 92, '"': 34, "'": 39, "?": 63,
    }
    decoded = bytearray()
    position = 0
    while position < len(body):
        character = body[position]
        if character != "\\" or position + 1 >= len(body):
            decoded.extend(character.encode("utf-8"))
            position += 1
            continue
        following = body[position + 1]
        if following in "01234567":
            end = position + 1
            while end < len(body) and end < position + 4 and body[end] in "01234567":
                end += 1
            decoded.append(int(body[position + 1 : end], 8) & 0xFF)
            position = end
        elif following == "x":
            digits = re.match(r"[0-9a-fA-F]{1,2}", body[position + 2 :])
            if digits:
                decoded.append(int(digits.group(0), 16))
                position += 2 + len(digits.group(0))
            else:
                decoded.extend(b"x")
                position += 2
        else:
            decoded.append(escapes.get(following, ord(following) if ord(following) < 128 else 63))
            position += 2
    return decoded.decode("utf-8", errors="replace").rstrip("\x00")


def _serialize_bits(value: str, identity: str, limit: int) -> dict[str, Any]:
    match = re.match(r"@bits\s+(-?\d+)\s+(\d+)\s*(\{.*\})?", value, re.DOTALL)
    items: list[dict[str, Any]] = []
    total = 0
    if match:
        total = max(0, int(match.group(1)))
        width = max(1, int(match.group(2)))
        words = [int(word) for word in re.findall(r"-?\d+", match.group(3) or "")]
        for position in range(min(total, limit)):
            word_index = position // width
            if word_index >= len(words):
                break
            items.append({"type": "bool", "value": bool((words[word_index] >> (position % width)) & 1)})
    return {
        "type": "list",
        "object_id": zlib.crc32(identity.encode("utf-8")),
        "items": items,
        **({"truncated": True} if total > len(items) else {}),
    }


def _serialize_table(value: str, identity: str) -> dict[str, Any]:
    lines = value.splitlines()
    chars = lines[0].startswith(CHAR_TABLE_MARKER)
    header = re.match(r"@(?:rows|chars)\s+(-?\d+)", lines[0])
    total = max(0, int(header.group(1))) if header else 0
    row_count = min(total, MAX_TABLE_ROWS)
    rows: list[dict[str, Any] | None] = [None] * row_count
    for line in lines[1:]:
        row_match = re.match(r"^(\d+)\s+(.*)$", line.strip())
        if not row_match or int(row_match.group(1)) >= row_count:
            continue
        row_index = int(row_match.group(1))
        row_identity = f"{identity}[{row_index}]"
        remainder = row_match.group(2)
        if remainder.startswith("@bits"):
            rows[row_index] = _serialize_bits(remainder, row_identity, MAX_TABLE_COLUMNS)
            continue
        sized = re.match(r"^(-?\d+)\s+(.*)$", remainder)
        if not sized:
            continue
        row = _serialize_cpp_value(sized.group(2), row_identity)
        if chars:
            row = _char_row(row)
        if int(sized.group(1)) > MAX_TABLE_COLUMNS:
            row["truncated"] = True
        rows[row_index] = row
    return {
        "type": "list",
        "object_id": zlib.crc32(identity.encode("utf-8")),
        "items": [
            row
            if row is not None
            else {"type": "str", "value": ""}
            if chars
            else {
                "type": "list",
                "object_id": zlib.crc32(f"{identity}[{position}]".encode("utf-8")),
                "items": [],
            }
            for position, row in enumerate(rows)
        ],
        **({"truncated": True} if total > row_count else {}),
    }



def _char_row(row: dict[str, Any]) -> dict[str, Any]:
    """Character codes of one row as a string; NUL stays in place so columns keep their index."""
    codes = [item.get("value") for item in row.get("items", [])]
    text = "".join(chr(code & 0xFF) if isinstance(code, int) and code else "\0" for code in codes)
    return {"type": "str", "value": text.rstrip("\0")}


def _flatten_base_classes(parts: list[str]) -> list[str]:
    """Inline libstdc++ base-class subobjects such as `<std::__pair_base<...>> = {...}`."""
    flattened: list[str] = []
    for part in parts:
        if part == "<No data fields>":
            continue
        base = re.match(r"^<.*>\s*=\s*\{(.*)\}$", part, re.DOTALL)
        if base:
            flattened.extend(_flatten_base_classes(_split_cpp_items(base.group(1))))
        else:
            flattened.append(part)
    return flattened


def _split_cpp_items(value: str) -> list[str]:
    parts: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    escaped = False
    for index, character in enumerate(value):
        if quote:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue
        if character in {'"', "'"}:
            quote = character
        elif character in "{[(<":
            depth += 1
        elif character in "}])>":
            depth = max(0, depth - 1)
        elif character == "," and depth == 0:
            parts.append(value[start:index].strip())
            start = index + 1
    tail = value[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _expand_cpp_repeats(parts: list[str], limit: int = MAX_VALUE_ITEMS) -> list[str]:
    expanded: list[str] = []
    repeat_pattern = re.compile(r"^(.*?)\s*<repeats\s+(\d+)\s+times>$")
    for part in parts:
        match = repeat_pattern.match(part)
        if not match:
            expanded.append(part)
            continue
        count = min(int(match.group(2)), limit + 1 - len(expanded))
        expanded.extend([match.group(1).strip()] * max(0, count))
        if len(expanded) > limit:
            break
    return expanded


# `-D_GLIBCXX_ASSERTIONS` failure (`a[5]` on a 3-element vector), printed into the program output:
# `c:\...\stl_vector.h:1045: ... operator[](...) [with ...]: Assertion '__n < this->size()' failed.`
# GDB built with Python loads libstdc++'s pretty printers, which write containers their own way
# (`std::vector of length 3, capacity 3 = {…}`); without them every GDB prints alike. A GDB
# without Python refuses the setting and goes on.
PLAIN_VALUES = ("-nx", "-iex", "set auto-load python-scripts off")
LIBSTDCXX_ASSERTION = re.compile(r"(?:[A-Za-z]:)?[\\/][^\n:]*:\d+: [^\n]*?Assertion '([^'\n]*)' failed\.\r?\n?")


def _clean_program_output(text: str) -> str:
    text = LIBSTDCXX_ASSERTION.sub("", text)
    text = re.sub(r"\[Inferior\s+\d+[^\]]*\]\s*", "", text)
    cleaned: list[str] = []
    metadata = re.compile(
        r"^(?:Breakpoint \d+|\[Inferior |\[New Thread |\[Thread |"
        # GDB's own warnings go to its stderr; a "warning: " line here is the program's.
        r"During startup program )"
    )
    signal = re.compile(r"^(?:Program|Thread \d+.*?) received signal ")
    for line in text.splitlines(keepends=True):
        # GDB follows a signal report with the faulting frame and source line;
        # the stopped program cannot print anything after it.
        if signal.match(line.strip()):
            # GDB opens the report with a newline of its own ("\nProgram received signal").
            if cleaned and cleaned[-1].endswith("\n"):
                cleaned[-1] = cleaned[-1][:-1]
                if cleaned[-1].endswith("\r"):
                    cleaned[-1] = cleaned[-1][:-1]
            break
        if metadata.match(line.strip()):
            continue
        if line.strip() == LIMIT_MARKER:
            continue
        cleaned.append(line)
    # A leading newline is the program's own (`cout << "\n";` on its own line), so it stays.
    return "".join(cleaned)


def _execution_status(output: str, errors: str) -> tuple[str, dict[str, str] | None]:
    signal_match = re.search(
        r"(?:Program|Thread\s+\d+(?:\s+\"[^\"]*\")?)\s+received signal\s+([A-Z0-9_]+|\?),\s*([^\r\n]+)",
        output,
    )
    # Newer Windows runtimes end `abort()` with an exception GDB has no name for (`signal ?`).
    aborted = bool(signal_match) and signal_match.group(1) == "?"
    if signal_match and not aborted:
        error = {
            "type": signal_match.group(1),
            "message": signal_match.group(2).strip(),
        }
        return "exception", error
    exit_match = re.search(
        r"\[Inferior\s+\d+\s+\(process\s+\d+\)\s+exited with code\s+(\w+)\]",
        output,
    )
    if aborted or exit_match and exit_match.group(1).strip() not in {"0", "00"}:
        thrown = re.search(
            r"terminate called after throwing an instance of '([^']+)'"
            r"(?:\s*\n\s*what\(\):\s*([^\r\n]*))?",
            errors,
        )
        if thrown:
            return "exception", {
                "type": thrown.group(1),
                "message": (thrown.group(2) or "").strip() or "Uncaught C++ exception.",
            }
        # `assert` prints its condition to stderr, then aborts with exit code 3.
        failed = re.search(r"Assertion failed[:!]?\s*([^\r\n]*?)(?:,\s*file\s+[^,\r\n]+,\s*line\s+\d+)?\s*$", errors, re.M)
        if failed:
            condition = failed.group(1).strip()
            return "exception", {
                "type": "AssertionFailed",
                "message": f"assert({condition}) failed." if condition else "An assert failed.",
            }
        checked = LIBSTDCXX_ASSERTION.search(output) or LIBSTDCXX_ASSERTION.search(errors)
        if checked:
            condition = checked.group(1)
            # An index check (`__n < this->size()`) is what `.at()` reports as out_of_range; others (`!this->empty()`) are not.
            if "size()" in condition:
                return "exception", {"type": "std::out_of_range", "message": f"Index out of range: {condition} failed."}
            return "exception", {"type": "AssertionFailed", "message": f"Standard library check failed: {condition}."}
        if aborted:
            return "exception", {"type": "Aborted", "message": "The program called abort()."}
        # GDB prints the exit code in octal (`exited with code 012` is 10).
        raw = exit_match.group(1).strip()
        code = int(raw, 8) if re.fullmatch(r"[0-7]+", raw) else raw
        return "exception", {
            "type": "NonZeroExit",
            "message": f"Program exited with code {code}.",
        }
    fatal = "\n".join(
        line for line in errors.splitlines() if "index cache directory" not in line
    ).strip()
    if "No such file or directory" in fatal or "Error creating process" in fatal:
        return "exception", {"type": "DebuggerError", "message": fatal[:2_000]}
    return "completed", None


def _debugger_error(line: int, errors: str) -> dict[str, str]:
    detail = next(
        (
            text.strip()
            for text in errors.splitlines()
            if text.strip()
            and "index cache directory" not in text
            and "Error in sourced command file" not in text
        ),
        "GDB stopped executing the trace commands.",
    )
    location = f" at line {line}" if line else ""
    return {
        "type": "DebuggerError",
        "message": f"The C++ tracer could not read the program state{location}: {detail}"[:2_000],
    }
