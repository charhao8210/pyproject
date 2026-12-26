from __future__ import annotations

import math
import types
from collections import deque
from dataclasses import dataclass, field
from typing import Any


MAX_DEPTH = 4
MAX_ITEMS = 50
MAX_STRING_LENGTH = 1_000
# Runs of trailing zeros at least this long are folded into one note in the UI.
MIN_TRAILING_FILL = 10
# Longer sequences are not checked for an all-zero unread tail.
MAX_TAIL_SCAN_ITEMS = 1_000_000
EMPTY_LIST_SIZE = [].__sizeof__()


@dataclass
class SerializationContext:
    seen: set[int] = field(default_factory=set)
    max_depth: int = MAX_DEPTH
    max_items: int = MAX_ITEMS
    # Links followed without going a level deeper (`node.next`), shared by the whole step.
    links: int = 0
    # Serialized lists by object id: this step's, and the step's before it.
    lists: dict[int, dict[str, Any]] = field(default_factory=dict)
    before: dict[int, dict[str, Any]] = field(default_factory=dict)


def serialize_locals(
    values: dict[str, Any],
    *,
    context: SerializationContext | None = None,
) -> dict[str, dict[str, Any]]:
    context = context or SerializationContext()
    return {
        name: serialize_value(value, context=context)
        for name, value in values.items()
        if not name.startswith("__")
    }


def serialize_value(
    value: Any,
    *,
    context: SerializationContext | None = None,
    depth: int = 0,
) -> dict[str, Any]:
    context = context or SerializationContext()

    if value is None:
        return {"type": "none", "value": None}
    if isinstance(value, bool):
        return {"type": "bool", "value": value}
    if isinstance(value, int):
        return {"type": "int", "value": value}
    if isinstance(value, float):
        rendered = value if math.isfinite(value) else str(value)
        return {"type": "float", "value": rendered}
    if isinstance(value, str):
        if len(value) <= MAX_STRING_LENGTH:
            return {"type": "str", "value": value}
        return {
            "type": "str",
            "value": value[:MAX_STRING_LENGTH],
            "truncated": True,
        }
    if isinstance(value, bytes):
        return {
            "type": "bytes",
            "value": value[:100].hex(),
            "truncated": len(value) > 100,
        }

    if isinstance(value, (list, tuple, dict, set, frozenset, deque)):
        return _serialize_container(value, context, depth)

    if isinstance(value, types.FunctionType) or type(value).__module__ in {"typing", "functools"}:
        # `List`, `Optional[int]` and a function under `@lru_cache` are the program's text, not state.
        return {"type": "function", "value": getattr(value, "__name__", type(value).__name__)}
    if isinstance(value, range):
        return {
            "type": "range",
            "value": {
                "start": value.start,
                "stop": value.stop,
                "step": value.step,
            },
        }

    fields = _instance_fields(value)
    if fields is not None:
        return _serialize_instance(value, fields, context, depth)

    type_name = "type" if isinstance(value, type) else type(value).__name__  # a class under `ABC` too
    return {
        "type": "object",
        "class_name": type_name,
        "object_id": id(value),
        "value": str(value) if isinstance(value, complex) else f"<{type_name}>",
    }


# Program structure, never an object whose fields are state.
_NOT_INSTANCES = (
    type, types.ModuleType, types.SimpleNamespace, types.MethodType, types.BuiltinFunctionType,
    types.GeneratorType, types.CodeType, types.FrameType,
)


def _instance_fields(value: Any) -> dict[str, Any] | None:
    """An instance of a class the program defined: its own attributes (`vars`, which reads the
    instance dict and never runs a property or `__getattr__`)."""
    if isinstance(value, _NOT_INSTANCES) or type(value).__module__ in {"builtins", "app.tracer"}:
        return None
    try:
        fields = vars(value)
    except TypeError:
        return None
    return dict(fields) if isinstance(fields, dict) else None


def _serialize_instance(
    value: Any,
    fields: dict[str, Any],
    context: SerializationContext,
    depth: int,
) -> dict[str, Any]:
    """`head = Node(10)` as `{value: 10, next: ...}`: a dict of its fields carrying the class
    name, so Variables lists the fields and marks the ones a line changes (20 -> 99)."""
    object_id = id(value)
    if object_id in context.seen:
        return {"type": "reference", "object_id": object_id}
    context.seen.add(object_id)
    result: dict[str, Any] = {"type": "dict", "class_name": type(value).__name__, "object_id": object_id}
    if depth >= context.max_depth:
        result["truncated"] = True
        return result
    names = [name for name in fields if not name.startswith("__")]
    entries = []
    for name in names[: context.max_items]:
        field_value = fields[name]
        child_depth = depth + 1
        if type(field_value) is type(value) and context.links < context.max_items:
            # A node's `next` (or `left`) is not a level deeper, so a whole linked list is read,
            # up to `max_items` links per step.
            context.links += 1
            child_depth = depth
        # `self.__items` is stored as `_Stack__items`: shown as the program writes it.
        private = next((f"_{owner.__name__.lstrip('_')}__" for owner in type(value).__mro__ if name.startswith(f"_{owner.__name__.lstrip('_')}__")), None)
        shown = f"__{name[len(private):]}" if private else name
        entries.append({"key": {"type": "str", "value": shown}, "value": serialize_value(field_value, context=context, depth=child_depth)})
    result["entries"] = entries
    if len(names) > context.max_items:
        result["truncated"] = True
    return result


def _serialize_container(
    value: list[Any] | tuple[Any, ...] | dict[Any, Any] | set[Any] | frozenset[Any],
    context: SerializationContext,
    depth: int,
) -> dict[str, Any]:
    object_id = id(value)
    if object_id in context.seen:
        return {"type": "reference", "object_id": object_id}

    context.seen.add(object_id)
    # A deque is drawn as a list (like a decoded C++ deque); defaultdict and Counter as a dict.
    type_name = "list" if isinstance(value, deque) else "dict" if isinstance(value, dict) else type(value).__name__
    result: dict[str, Any] = {"type": type_name, "object_id": object_id}
    if isinstance(value, deque):
        result["class_name"] = "deque"
    if type(value) is list:
        # CPython empties a list while `a.sort(key=f)` runs f, and gives it an allocated size of
        # -1, one pointer less than any other empty list: draw what it held before the sort.
        if not value and value.__sizeof__() < EMPTY_LIST_SIZE:
            result = {**context.before.get(object_id, result), "sorting": True}
        context.lists[object_id] = result
        if "items" in result:
            return result

    if depth >= context.max_depth:
        result["truncated"] = True
        return result

    if isinstance(value, dict):
        pairs = list(value.items())
        result["entries"] = [
            {
                "key": serialize_value(key, context=context, depth=depth + 1),
                "value": serialize_value(item, context=context, depth=depth + 1),
            }
            for key, item in pairs[: context.max_items]
        ]
        if len(pairs) > context.max_items:
            result["truncated"] = True
        return result

    items = list(value)
    result["items"] = [
        serialize_value(item, context=context, depth=depth + 1)
        for item in items[: context.max_items]
    ]
    if len(items) > context.max_items:
        result["truncated"] = True
        # The real size, so a view can say "0–49 of 80" instead of looking complete.
        result["length"] = len(items)
    if isinstance(value, (list, tuple)):
        unread_zero = None
        if context.max_items < len(items) <= MAX_TAIL_SCAN_ITEMS:
            last = items[-1]
            unread = len(items) - context.max_items
            zeros = items.count(last) - items[: context.max_items].count(last)
            if type(last) in (int, float, bool) and last == 0 and zeros == unread:
                unread_zero = serialize_value(last, context=context, depth=depth + 1)
        fill = trailing_fill(result["items"], len(items), unread_zero)
        if fill:
            result["fill"] = fill
            result["length"] = len(items)
    return result


def is_zero(value: dict[str, Any]) -> bool:
    return value.get("type") in {"int", "float", "bool"} and value.get("value") in (0, False)


def trailing_fill(
    items: list[dict[str, Any]],
    length: int,
    unread_zero: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Describe a long run of trailing zeros as `{"from": index, "value": zero}`.

    `items` holds the first entries of a sequence of `length`; entries past them
    count only when `unread_zero` says they were checked and are all that zero.
    """
    if length > len(items) and unread_zero is None:
        return None
    zero = unread_zero
    start = len(items)
    while start > 0 and is_zero(items[start - 1]) and (zero is None or items[start - 1] == zero):
        zero = items[start - 1]
        start -= 1
    if zero is None or length - start < MIN_TRAILING_FILL:
        return None
    return {"from": start, "value": zero}
