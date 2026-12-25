"""Linked List view: nodes as `[value | •]` boxes joined by `next` arrows.

Approved layout (2026-11-11): every variable pointing at a node is labelled above it (and kept
out of Variables), `∅` ends a list, a cycle draws a line back, a long list shows its first 6
and last 2 nodes with `… N …` between them, and nodes a variable points at are always drawn.
A node is an object of the program's own class with a link field (`next`, `nxt`, `link`, …;
`link_field`); the box shows its value
field (val/value/data/key). Built from the step's serialized values, which keep each node's
`object_id`, so shared and circular nodes stay one node.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .containers import QUEUE_HEAD, QUEUE_TAIL, entry_text

# What programs call the field that points at the next node, without case and underscores.
LINK_NAMES = ("next", "nxt", "nex", "link", "nextnode", "nextptr", "succ")
VALUE_FIELDS = ("val", "value", "data", "key")
# The value of a pointer to a node the program has deleted (`cpp_runner._serialize_list`).
FREED_NODE = {"type": "object", "class_name": "freed node", "value": "已釋放"}


def _index(value: Any, registry: dict[Any, dict[str, Any]]) -> None:
    if not isinstance(value, dict):
        return
    if value.get("object_id") is not None and value.get("type") != "reference":
        registry.setdefault(value["object_id"], value)
    for item in value.get("items", []):
        _index(item, registry)
    for entry in value.get("entries", []):
        _index(entry.get("key"), registry)
        _index(entry.get("value"), registry)


def _fields(node: dict[str, Any]) -> dict[str, Any]:
    return {entry["key"].get("value"): entry["value"] for entry in node.get("entries", []) if isinstance(entry.get("key"), dict)}


def link_field(names: Iterable[Any]) -> str | None:
    """Which of an object's fields points at the next node, None when none is named for it."""
    plain = {name.lower().replace("_", ""): name for name in names if isinstance(name, str)}
    return next((plain[name] for name in LINK_NAMES if name in plain), None)


def _link(node: dict[str, Any]) -> Any:
    fields = _fields(node)
    return fields.get(link_field(fields))


def _is_node(value: Any) -> bool:
    # A node past the serializer's limit has no fields: the chain before it ends in `more`.
    return (
        isinstance(value, dict)
        and value.get("type") == "dict"
        and value.get("class_name") not in (None, "dict")
        # A web page's `link = "http…"` is no pointer.
        and (_link(value) or {}).get("type") not in {None, "int", "float", "str", "bool"}
    )


def _node_text(node: dict[str, Any], language: str) -> str:
    fields = _fields(node)
    if not fields:
        return "…"
    name = next((field for field in VALUE_FIELDS if field in fields), None)
    if name is None:
        name = next((field for field in fields if field not in (link_field(fields), "prev")), None)
    value = fields.get(name) if name is not None else None
    if isinstance(value, dict) and value.get("type") in {"none", "bool", "int", "float", "str"}:
        return entry_text(value.get("value"), language)
    return "{…}" if value is not None else ""


def _is_freed(value: Any) -> bool:
    return isinstance(value, dict) and value.get("class_name") == FREED_NODE["class_name"]


def _names(serialized: dict[str, Any], registry: dict[Any, dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    """Everything that can hold a pointer, by the name it is labelled with: the variables, and
    the fields of an object that is no node itself (`l.head`). An object's fields are labelled
    once; a second name of it (`self` in the methods of `l`) is returned as an alias → name."""
    names: dict[str, Any] = {}
    owners: dict[Any, str] = {}
    aliases: dict[str, str] = {}
    for name, value in serialized.items():
        names[name] = value
        held = registry.get(value.get("object_id")) if isinstance(value, dict) else None
        if held is None or held.get("type") != "dict" or held.get("class_name") in (None, "dict") or _is_node(held):
            continue
        if held["object_id"] in owners:
            aliases[name] = owners[held["object_id"]]
            continue
        owners[held["object_id"]] = name
        names.update({f"{name}.{field}": item for field, item in _fields(held).items()})
    return names, aliases


def _pointers(step: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str], dict[Any, dict[str, Any]]]:
    """`_names` of the step, and every node in it by object id."""
    serialized = {**(step.get("globals") or {}), **(step.get("locals") or {})}
    registry: dict[Any, dict[str, Any]] = {}
    for value in serialized.values():
        _index(value, registry)
    nodes = {object_id: value for object_id, value in registry.items() if _is_node(value)}
    return *_names(serialized, registry), nodes


def pointer_targets(step: dict[str, Any]) -> dict[str, Any]:
    """Name (`head`, `l.head`) → the object id of the node it points at, in scope order."""
    names, _, nodes = _pointers(step)
    return {name: value["object_id"] for name, value in names.items() if isinstance(value, dict) and value.get("object_id") in nodes}


def linked_list_model(
    step: dict[str, Any], line_text: str, language: str, pointer_names: Iterable[str] = ()
) -> dict[str, Any]:
    """`pointer_names` held a node somewhere in the trace: null now, they are drawn `head → ∅`
    (`nulls`), so an emptied list is not mistaken for one out of scope and carried. `freed`
    still point at a node the program deleted (C++)."""
    names, aliases, nodes = _pointers(step)
    targets = {name: value["object_id"] for name, value in names.items() if isinstance(value, dict) and value.get("object_id") in nodes}
    pointer_names = set(pointer_names)
    nulls = [
        name
        for name, value in names.items()
        if name in pointer_names and isinstance(value, dict) and value.get("type") == "none"
    ]
    freed = [name for name, value in names.items() if _is_freed(value)]
    if not targets and not nulls and not freed:
        return {"renderer": "linked_list", "ready": False}
    following: dict[Any, Any] = {}
    for object_id, node in nodes.items():
        link = _link(node)
        if not isinstance(link, dict) or link.get("type") == "none":
            following[object_id] = None
        elif link.get("object_id") in nodes:
            following[object_id] = link["object_id"]
        else:
            following[object_id] = "freed" if _is_freed(link) else "more"
    pointed: dict[Any, list[str]] = {}
    for name, object_id in targets.items():
        pointed.setdefault(object_id, []).append(name)

    # Every node a variable reaches, then chains from the ones nothing points at (a reversal
    # half done has two), then whatever is left (a pure cycle).
    reached: list[Any] = []
    for start in pointed:
        current = start
        while current in nodes and current not in reached:
            reached.append(current)
            current = following.get(current)
    pointed_at = {following[object_id] for object_id in reached}
    starts = [object_id for object_id in pointed if object_id not in pointed_at] + list(pointed)
    placed: dict[Any, tuple[int, int]] = {}
    chains: list[tuple[list[Any], dict[str, Any], Any]] = []
    for start in starts:
        if start in placed:
            continue
        chain: list[Any] = []
        current = start
        while current in nodes and current not in placed:
            placed[current] = (len(chains), len(chain))
            chain.append(current)
            current = following.get(current)
        if current is None:
            end: dict[str, Any] = {"kind": "none"}
        elif current in ("more", "freed"):
            end = {"kind": current}
        elif placed[current][0] == len(chains):
            end = {"kind": "cycle", "to": str(current)}
        else:
            end = {"kind": "joins", "to": str(current), "text": _node_text(nodes[current], language)}
        chains.append((chain, end, current))

    # Rows keep their order between steps: the one holding the first variable (`head`) on top.
    order = {object_id: position for position, object_id in reversed(list(enumerate(targets.values())))}
    chains.sort(key=lambda chain: min((order[node] for node in chain[0] if node in order), default=len(order)))
    values = {str(object_id): _node_text(nodes[object_id], language) for object_id in placed}
    rows = []
    for chain, end, target in chains:
        keep = {position for position in range(len(chain)) if position < QUEUE_HEAD or position >= len(chain) - QUEUE_TAIL}
        keep |= {position for position, object_id in enumerate(chain) if object_id in pointed}
        if end["kind"] == "cycle":
            keep.add(chain.index(target))
        items: list[dict[str, Any]] = []
        last = -1
        for position in sorted(keep):
            if position - last > 1:
                items.append({"gap": position - last - 1})
            object_id = chain[position]
            items.append({"id": str(object_id), "text": values[str(object_id)], "pointers": pointed.get(object_id, [])})
            last = position
        rows.append({"items": items, "end": end})

    for alias, name in aliases.items():
        # In a method of `l`, `self.head.next` reads the node l.head points at.
        line_text = re.sub(rf"(?<![\w.]){re.escape(alias)}\.", f"{name}.", line_text)
    reading = [
        str(object_id)
        for name, object_id in targets.items()
        if re.search(rf"(?<![\w.]){re.escape(name)}\s*(?:\.|->)", line_text)
    ]
    return {
        "renderer": "linked_list",
        "ready": True,
        "name": next(iter([*targets, *nulls, *freed])),
        "size": len(placed),
        # Some chain goes on past what was read, so `size` is a lower bound.
        "partial": any(end["kind"] == "more" for _, end, _ in chains),
        "rows": rows,
        # Every drawn node's text by id, for `_mark_writes`.
        "values": values,
        "reading": list(dict.fromkeys(reading)),
        "nulls": nulls,
        "freed": freed,
        "uses": [*targets, *nulls, *freed],
    }
