from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass


MAX_SOURCE_LENGTH = 50_000

# Modules a program may import and the members it gets (tracer._safe_builtins hands out only
# these, so a module's own imports and helpers stay out of reach).
MODULE_MEMBERS: dict[str, frozenset[str]] = {
    "sys": frozenset({"stdin", "stdout", "stderr", "exit", "maxsize", "setrecursionlimit"}),
    "heapq": frozenset({
        "heapify", "heappop", "heappush", "heappushpop", "heapreplace", "merge", "nlargest", "nsmallest",
    }),
    "bisect": frozenset({"bisect", "bisect_left", "bisect_right", "insort", "insort_left", "insort_right"}),
    "collections": frozenset({"deque", "defaultdict", "Counter", "OrderedDict"}),
    "functools": frozenset({"cmp_to_key", "lru_cache", "cache", "reduce"}),
    "abc": frozenset({"ABC", "abstractmethod"}),
    "copy": frozenset({"copy", "deepcopy"}),
    "itertools": frozenset({
        "accumulate", "chain", "combinations", "combinations_with_replacement", "count", "cycle", "groupby",
        "islice", "pairwise", "permutations", "product", "repeat", "takewhile", "dropwhile", "zip_longest",
    }),
    "random": frozenset({"choice", "choices", "randint", "random", "randrange", "sample", "seed", "shuffle", "uniform"}),
    "string": frozenset({"ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits", "hexdigits", "octdigits", "punctuation", "whitespace"}),
    "typing": frozenset({
        "Any", "Callable", "DefaultDict", "Deque", "Dict", "FrozenSet", "Generic", "Iterable", "Iterator", "List",
        "Mapping", "Optional", "Sequence", "Set", "Tuple", "TypeVar", "Union",
    }),
    "math": frozenset({
        "acos", "asin", "atan", "atan2", "ceil", "comb", "cos", "dist", "e", "exp", "factorial",
        "floor", "fsum", "gcd", "hypot", "inf", "isqrt", "lcm", "log", "log10", "log2", "perm",
        "pi", "pow", "prod", "sin", "sqrt", "tan", "trunc",
    }),
}
SAFE_BUILTIN_NAMES = frozenset({
    "abs", "all", "any", "bin", "bool", "bytes", "callable", "chr", "classmethod", "complex", "dict", "divmod",
    "enumerate", "filter", "float", "format", "frozenset", "hash", "hex", "id", "int", "isinstance", "issubclass",
    "iter", "len", "list", "map", "max", "min", "next", "object", "oct", "ord", "pow", "print", "property", "range",
    "repr", "reversed", "round", "set", "slice", "sorted", "staticmethod", "str", "sum", "super", "tuple", "type", "zip",
    "NotImplemented", "__build_class__",
    # Every exception: they only end a program or are caught by it.
    *(name for name, value in vars(builtins).items() if isinstance(value, type) and issubclass(value, BaseException)),
})
# The tracer hands these out in a version of its own.
_REPLACED_BUILTINS = {"input", "exit", "quit", "getattr", "hasattr"}


def is_special(name: str) -> bool:
    """`__class__`, the kind of name that leads out of the program; not a class's private `__items`."""
    # `str.` and not `name.`: a program could hand `getattr` a str of its own with other methods.
    return str.startswith(name, "__") and str.endswith(name, "__")


@dataclass(frozen=True)
class ValidationIssue:
    message: str
    line: int | None = None
    column: int | None = None

    def as_dict(self) -> dict[str, str | int | None]:
        return {
            "message": self.message,
            "line": self.line,
            "column": self.column,
        }


class SourceValidationError(ValueError):
    def __init__(self, issues: list[ValidationIssue]):
        super().__init__(issues[0].message if issues else "Invalid source code")
        self.issues = issues


class _SafetyVisitor(ast.NodeVisitor):
    blocked_calls = {"open", "eval", "exec", "compile", "__import__"}

    def __init__(self, own_names: set[str]) -> None:
        self.issues: list[ValidationIssue] = []
        # Builtins the program neither has here nor defines itself.
        self.unsupported = {
            name for name in dir(builtins)
            if not name.startswith("_") and name not in SAFE_BUILTIN_NAMES | _REPLACED_BUILTINS | self.blocked_calls | own_names
        }

    def _reject(self, node: ast.AST, message: str) -> None:
        self.issues.append(
            ValidationIssue(
                message=message,
                line=getattr(node, "lineno", None),
                column=(getattr(node, "col_offset", 0) + 1)
                if hasattr(node, "col_offset")
                else None,
            )
        )

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name not in MODULE_MEMBERS:
                self._reject(node, _no_module(alias.name))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        members = MODULE_MEMBERS.get(node.module or "")
        if node.level or members is None:
            self._reject(node, _no_module("." * node.level + (node.module or "")))
            return
        for alias in node.names:
            if alias.name not in members and alias.name != "*":
                self._reject(node, f"網站不支援 {node.module} 的 {alias.name}。可以用的有：{', '.join(sorted(members))}。")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._reject(node, "Async code is not supported in the MVP.")

    def visit_Await(self, node: ast.Await) -> None:
        self._reject(node, "Async code is not supported in the MVP.")

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._reject(node, "Async code is not supported in the MVP.")

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._reject(node, "Async code is not supported in the MVP.")

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in self.blocked_calls:
            self._reject(node, f"Calling {node.func.id}() is not allowed.")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # `super().__init__()` calls the parent's constructor; nothing further can be read from it.
        if is_special(node.attr) and node.attr != "__init__":
            self._reject(node, "Dunder attribute access is not allowed.")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "__builtins__":
            self._reject(node, "Access to __builtins__ is not allowed.")
        elif node.id in self.unsupported:
            self._reject(node, f"網站不支援 {node.id}。")


def _no_module(name: str) -> str:
    return f"網站不支援 import {name}。可以用的模組有：{', '.join(sorted(MODULE_MEMBERS))}。"


def _own_names(tree: ast.AST) -> set[str]:
    """Every name the program gives a meaning of its own, wherever it does."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
    return names


def validate_source(source: str) -> ast.Module:
    if len(source) > MAX_SOURCE_LENGTH:
        raise SourceValidationError(
            [ValidationIssue(f"Source code must be at most {MAX_SOURCE_LENGTH} characters.")]
        )

    try:
        tree = ast.parse(source, filename="<user_code>", mode="exec")
        # `return` outside a function and `break` outside a loop are only found here.
        compile(tree, "<user_code>", "exec")
    except SyntaxError as error:
        raise SourceValidationError(
            [
                ValidationIssue(
                    message=error.msg,
                    line=error.lineno,
                    column=error.offset,
                )
            ]
        ) from error

    visitor = _SafetyVisitor(_own_names(tree))
    visitor.visit(tree)
    if visitor.issues:
        raise SourceValidationError(visitor.issues)
    return tree
