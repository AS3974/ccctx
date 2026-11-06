"""Turn a source file into chunks: real symbols where we can parse, windows where we can't."""

from tree_sitter_language_pack import get_parser

# File extension -> tree-sitter language name
LANGUAGES = {
    ".py": "python",
    ".go": "go",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".sql": "sql",
}

# Node types that count as a standalone symbol, per language
SYMBOL_NODES = {
    "python": {"function_definition": "function", "class_definition": "class"},
    "go": {
        "function_declaration": "function",
        "method_declaration": "method",
        "type_declaration": "type",
    },
    "javascript": {
        "function_declaration": "function",
        "class_declaration": "class",
        "method_definition": "method",
    },
    "typescript": {
        "function_declaration": "function",
        "class_declaration": "class",
        "method_definition": "method",
    },
    "sql": {},  # no symbol-level nodes; always falls back to windows
}

WINDOW_LINES = 60
WINDOW_OVERLAP = 10


def detect_language(path) -> str | None:
    return LANGUAGES.get(path.suffix.lower())


def _node_name(node) -> str | None:
    child = node.child_by_field_name("name")
    if child is not None:
        return child.text.decode("utf-8", "replace")
    return None


def _collect(node, kinds, lines, out):
    """Depth-first walk; record every node whose type is a symbol type."""
    kind = kinds.get(node.type)
    if kind:
        start, end = node.start_point[0], node.end_point[0]
        # include decorators / attached comments sitting directly above
        parent = node.parent
        if parent is not None and parent.type in ("decorated_definition", "export_statement"):
            start = parent.start_point[0]
        out.append(
            {
                "name": _node_name(node),
                "kind": kind,
                "start_line": start + 1,
                "end_line": end + 1,
                "code": "\n".join(lines[start : end + 1]),
            }
        )
    for child in node.children:
        _collect(child, kinds, lines, out)


def _windows(lines) -> list[dict]:
    """Fallback: overlapping fixed-size windows so no region is lost at a boundary."""
    chunks = []
    step = WINDOW_LINES - WINDOW_OVERLAP
    for start in range(0, max(len(lines), 1), step):
        end = min(start + WINDOW_LINES, len(lines))
        if end <= start:
            break
        chunks.append(
            {
                "name": None,
                "kind": "chunk",
                "start_line": start + 1,
                "end_line": end,
                "code": "\n".join(lines[start:end]),
            }
        )
        if end == len(lines):
            break
    return chunks


def chunk_source(source: str, language: str | None) -> tuple[list[dict], bool]:
    """Return (chunks, parsed_ok). Falls back to windows when parsing yields nothing."""
    lines = source.splitlines()
    if not lines:
        return [], False

    if language and language in SYMBOL_NODES:
        try:
            tree = get_parser(language).parse(source.encode("utf-8"))
            found: list[dict] = []
            _collect(tree.root_node, SYMBOL_NODES[language], lines, found)
            if found:
                return found, True
        except Exception:
            pass

    return _windows(lines), False
