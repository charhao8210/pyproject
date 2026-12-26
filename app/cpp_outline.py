"""A C++ program's functions, loops, conditions and simple statements as a Python syntax tree.

`chooser.table_uses` and the analyzer's maze rules ask how the code uses a table; through this
outline they ask it of both languages with the same rules. It is never run or shown, and a
statement that does not translate becomes `pass`.
"""

from __future__ import annotations

import ast
import re

from .cpp_source import _matching_close, _skip_spaces, _split_top_level, strip_code

_LABEL = re.compile(r"(?:public|private|protected|default)\s*:(?!:)|case\b[^:;{}]*:(?!:)")
_KEYWORD = re.compile(r"(if|for|while|switch|do)\b")
_CAST = re.compile(r"\(\s*(?:(?:unsigned|signed|long|short|int|char|bool|double|float|ll)\s*)+\)\s*(?=[\w(])")
_DECLARATION = re.compile(
    r"(?:(?:const|static|constexpr|unsigned|signed|register)\s+)*"
    r"(?:long\s+long(?:\s+int)?|long\s+(?:int|double)|[A-Za-z_][\w:]*(?:\s*<[^;(){}=]*>)?)"
    r"(?:\s*[&*]+\s*|\s+)(?=[A-Za-z_]\w*\s*(?:[=,(\[{]|$))"
)
_DECLARATOR = re.compile(r"\s*[&*]*\s*([A-Za-z_]\w*)\s*(?:\[[^\[\]]*\]\s*)*(?:=(.*)|[({](.*)[)}])?\s*\Z", re.DOTALL)
_INDEX_MOVE = re.compile(r"\[\s*(?:(\+\+|--)\s*([A-Za-z_]\w*)|([A-Za-z_]\w*)\s*(\+\+|--))\s*\]")
_STEP = re.compile(r"\s*(?:(\+\+|--)([^=]+)|([^=]+?)(\+\+|--))\s*\Z")
_CONSTANTS = {"true": "True", "false": "False", "nullptr": "None", "NULL": "None"}


def cpp_outline(source: str) -> ast.Module:
    # shortcut: loops written through a macro (`rep(i, 0, n)`) are not seen as loops; expand
    # `#define` lines first if programs using them are drawn wrongly.
    text = strip_code(source)
    lines: list[str] = []

    def emit(depth: int, code: str, otherwise: str = "pass") -> None:
        lines.append(" " * depth + (code if _parses(code) else otherwise))

    def body(position: int, depth: int) -> int:
        before = len(lines)
        end = statement(position, depth)
        if len(lines) == before:
            lines.append(" " * depth + "pass")
        return end

    def block(position: int, depth: int) -> int:
        """Every statement up to the `}` that closes this block."""
        while (position := _skip_spaces(text, position)) < len(text) and text[position] != "}":
            position = statement(position, depth)
        return position + 1

    def statement(position: int, depth: int) -> int:
        """Translate the statement at `position`; the offset after it."""
        position = _skip_spaces(text, position)
        while label := _LABEL.match(text, position):
            position = _skip_spaces(text, label.end())
        if position >= len(text) or text[position] in ";})":
            return position + 1
        if text[position] == "{":
            return block(position + 1, depth)
        keyword = _KEYWORD.match(text, position)
        if keyword and keyword.group(1) == "do":
            emit(depth, "while unknown:")
            end = body(keyword.end(), depth + 1)
            return text.find(";", end) + 1 or len(text)
        opening = _skip_spaces(text, keyword.end()) if keyword else len(text)
        if keyword and text[opening : opening + 1] == "(":
            closing = _matching_close(text, opening)
            if closing is None:
                return len(text)
            header, otherwise = _header(keyword.group(1), text[opening + 1 : closing])
            emit(depth, header, otherwise)
            end = body(closing + 1, depth + 1)
            following = _skip_spaces(text, end)
            if keyword.group(1) == "if" and re.match(r"else\b", text[following:]):
                lines.append(" " * depth + "else:")
                end = body(following + 4, depth + 1)
            return end
        end = position
        while end < len(text) and text[end] not in ";}":
            if text[end] == "{" and (definition := _definition(text[position:end])) is not None:
                if definition:
                    lines.append(" " * depth + definition)
                    return body(end, depth + 1)
                return block(end + 1, depth)  # a struct's members, a namespace
            closing = _matching_close(text, end) if text[end] in "([{" else end
            if closing is None:
                return len(text)
            end = closing + 1
        # `st[++top] = x` moves `top` before the statement, `x = st[top--]` after it.
        moves = list(_INDEX_MOVE.finditer(text, position, end))
        before = [f"{move[2]} {move[1][0]}= 1" for move in moves if move[1]]
        after = [f"{move[3]} {move[4][0]}= 1" for move in moves if move[4]]
        for code in (*before, *_simple(text[position:end]), *after):
            emit(depth, code)
        return end + (text[end : end + 1] == ";")

    position = 0
    while position < len(text):
        position = statement(position, 0)
    try:
        return ast.parse("\n".join(lines))
    except (SyntaxError, ValueError, RecursionError):
        return ast.Module(body=[], type_ignores=[])


def _parses(code: str) -> bool:
    try:
        ast.parse(f"{code} pass" if code.endswith(":") else code)
    except (SyntaxError, ValueError):
        return False
    return True


def _definition(head: str) -> str | None:
    """`def name(parameters):` for the text before a function's or named lambda's `{`, "" for a
    struct or namespace, None when the brace belongs to an expression (`int a[] = {1, 2}`)."""
    if re.match(r"(?:typedef\s+)?(?:struct|class|union|namespace|extern)\b", head) and "(" not in head:
        return ""
    found = re.search(r"([A-Za-z_]\w*)\s*=\s*\[[^\[\]]*\]\s*\(", head) or re.match(r"[^=(]*?([A-Za-z_]\w*)\s*\(", head)
    closing = _matching_close(head, found.end() - 1) if found else None
    if closing is None or not re.match(r"\s*(?:(?:const|noexcept|override|mutable)\s*)*(?:->[^{]*|:[^{]*)?\Z", head[closing + 1 :]):
        return None
    names = [re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)*\Z", part.split("=")[0]) for part in _split_top_level(head[found.end() : closing])]
    return f"def {found.group(1)}({', '.join(name.group(1) for name in names if name)}):"


def _header(keyword: str, inside: str) -> tuple[str, str]:
    """The Python header of a loop or condition, and the one to use when that does not parse."""
    if keyword != "for":
        name = "while" if keyword == "while" else "if"
        return f"{name} {_expression(inside)}:", f"{name} unknown:"
    parts = inside.split(";")
    if len(parts) == 1:
        target, _, iterated = re.sub("::", "  ", inside).partition(":")
        names = re.search(r"\[([^\[\]]*)\]\s*\Z", target) or re.search(r"(\w+)\s*\Z", target)
        return f"for {names.group(1) if names else '_'} in {_expression(iterated)}:", "for _ in unknown:"
    step = re.search(r"([A-Za-z_]\w*)\s*(?:\+\+|--|[-+]=)|(?:\+\+|--)\s*([A-Za-z_]\w*)", parts[-1])
    if not step:
        return f"while {_expression(parts[1])}:", "while unknown:"
    counter = step.group(1) or step.group(2)
    limit = re.split(r"[<>]=?|!=", parts[1], maxsplit=1)[-1]
    return f"for {counter} in range({_expression(limit)}):", f"for {counter} in range(0):"


def _simple(statement: str) -> list[str]:
    """`int u = q.front(), w = 2` → `u = q.front()`, `w = 2`; `vis[v] = 1, q.push(v)` → both."""
    statement = statement.strip()
    if word := re.match(r"(return|continue|break|using|typedef|template|goto|throw|delete)\b", statement):
        if word.group(1) not in {"return", "continue", "break"}:
            return []
        return [f"{word.group(1)} {_expression(statement[word.end() :])}".strip()]
    if bound := re.match(r"(?:const\s+)?auto\s*&{0,2}\s*\[([^\[\]]*)\]\s*=(.*)\Z", statement, re.DOTALL):
        return [f"{bound.group(1)} = {_expression(bound.group(2))}"]
    declared = _DECLARATION.match(statement)
    if not declared:
        return [
            f"{_expression(step[2] or step[3])} {(step[1] or step[4])[0]}= 1" if (step := _STEP.match(part)) else _expression(part)
            for part in _split_top_level(statement)
        ]
    declarators = [_DECLARATOR.match(part) for part in _split_top_level(statement[declared.end() :])]
    return [f"{part.group(1)} = {_expression(part.group(2) or part.group(3))}" for part in declarators if part and (part.group(2) or part.group(3))]


def _expression(text: str) -> str:
    text = re.sub(r"\+\+|--", "", _CAST.sub("", text))
    text = text.replace("&&", " and ").replace("||", " or ").replace("->", ".").replace("::", ".")
    text = re.sub(r"!(?!=)", " not ", text)
    text = re.sub(r"\b(\d+)(?:[uU]?[lL]{1,2}|[uU])\b", r"\1", text)
    text = re.sub(r"\b(?:true|false|nullptr|NULL)\b", lambda match: _CONSTANTS[match.group(0)], text)
    text = re.sub(r"([A-Za-z_]\w*(?:\s*\[[^\[\]]*\])*)\s*\.\s*(?:size|length)\s*\(\s*\)", r"len(\1)", text)
    return " ".join(text.replace("{", "(").replace("}", ")").split())
