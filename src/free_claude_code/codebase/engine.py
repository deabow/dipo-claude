"""Dipo Code v3.0: Fast AST & Multi-Language Codebase Intelligence Engine."""

from __future__ import annotations

import ast
import fnmatch
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".next",
        ".nuxt",
        "target",
        "coverage",
        ".tox",
        ".eggs",
    }
)

_CODE_EXTENSIONS = frozenset(
    {
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".cs",
        ".cpp",
        ".cc",
        ".c",
        ".h",
        ".hpp",
        ".rb",
        ".php",
        ".swift",
    }
)

_MAX_FILE_BYTES = 512_000

_JS_TS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?P<kind>class|function|interface|type|enum)\s+(?P<name>[A-Za-z_$][A-Za-z0-9_$]*)",
)
_JS_CONST_FN_RE = re.compile(
    r"^\s*(?:export\s+)?const\s+(?P<name>[A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?\(",
)
_GO_SYMBOL_RE = re.compile(
    r"^\s*(?P<kind>func|type)\s+(?:\([^)]+\)\s*)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
)
_RUST_SYMBOL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?P<kind>fn|struct|enum|trait|impl)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
)


@dataclass(frozen=True, slots=True)
class SymbolEntry:
    """One extracted code symbol."""

    name: str
    kind: str
    file: str
    line: int
    end_line: int | None = None
    parent: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _iter_code_files(root: Path, *, max_depth: int = 8) -> list[Path]:
    root = root.resolve()
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    found: list[Path] = []
    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        depth = len(current.parts) - root_depth
        dirnames[:] = sorted(
            d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")
        )
        if depth >= max_depth:
            dirnames[:] = []
        for fname in sorted(filenames):
            p = current / fname
            if p.suffix.lower() in _CODE_EXTENSIONS:
                try:
                    if p.stat().st_size <= _MAX_FILE_BYTES:
                        found.append(p)
                except OSError:
                    continue
    return found


def _extract_python_symbols(path: Path, rel_path: str) -> list[SymbolEntry]:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=rel_path)
    except (OSError, SyntaxError, ValueError):
        return []
    symbols: list[SymbolEntry] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            symbols.append(
                SymbolEntry(
                    name=node.name,
                    kind="class",
                    file=rel_path,
                    line=node.lineno,
                    end_line=getattr(node, "end_lineno", None),
                )
            )
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append(
                        SymbolEntry(
                            name=child.name,
                            kind="method",
                            file=rel_path,
                            line=child.lineno,
                            end_line=getattr(child, "end_lineno", None),
                            parent=node.name,
                        )
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(
                SymbolEntry(
                    name=node.name,
                    kind="function",
                    file=rel_path,
                    line=node.lineno,
                    end_line=getattr(node, "end_lineno", None),
                )
            )
    return symbols


def _extract_regex_symbols(path: Path, rel_path: str) -> list[SymbolEntry]:
    ext = path.suffix.lower()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    symbols: list[SymbolEntry] = []
    for idx, line in enumerate(lines, start=1):
        if ext in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
            m = _JS_TS_SYMBOL_RE.match(line)
            if m:
                symbols.append(
                    SymbolEntry(
                        name=m.group("name"),
                        kind=m.group("kind"),
                        file=rel_path,
                        line=idx,
                    )
                )
                continue
            m2 = _JS_CONST_FN_RE.match(line)
            if m2:
                symbols.append(
                    SymbolEntry(
                        name=m2.group("name"),
                        kind="function",
                        file=rel_path,
                        line=idx,
                    )
                )
        elif ext == ".go":
            m = _GO_SYMBOL_RE.match(line)
            if m:
                symbols.append(
                    SymbolEntry(
                        name=m.group("name"),
                        kind=m.group("kind"),
                        file=rel_path,
                        line=idx,
                    )
                )
        elif ext == ".rs":
            m = _RUST_SYMBOL_RE.match(line)
            if m:
                symbols.append(
                    SymbolEntry(
                        name=m.group("name"),
                        kind=m.group("kind"),
                        file=rel_path,
                        line=idx,
                    )
                )
    return symbols


def extract_file_symbols(path: Path, *, root: Path | None = None) -> list[SymbolEntry]:
    """Extract structural symbols from a single source file."""
    resolved = path.resolve()
    rel = (
        str(resolved.relative_to(root.resolve())).replace("\\", "/")
        if root is not None
        else str(resolved).replace("\\", "/")
    )
    if resolved.suffix.lower() == ".py":
        return _extract_python_symbols(resolved, rel)
    return _extract_regex_symbols(resolved, rel)


def build_repo_map(
    root_path: str | Path,
    *,
    max_files: int = 60,
    max_depth: int = 5,
) -> dict[str, Any]:
    """Build a compact AST structural Repo Map of a project directory."""
    root = Path(root_path).resolve()
    files = _iter_code_files(root, max_depth=max_depth)
    total_files = len(files)
    selected = files[: max(1, min(int(max_files), 200))]
    entries: list[dict[str, Any]] = []
    lines: list[str] = [f"# Repo Map: {root.name} ({total_files} code files)"]

    for file_path in selected:
        syms = extract_file_symbols(file_path, root=root)
        rel = str(file_path.relative_to(root)).replace("\\", "/")
        entries.append({"file": rel, "symbols": [s.to_dict() for s in syms]})
        if syms:
            compact = ", ".join(
                f"{s.parent}.{s.name}:{s.line}" if s.parent else f"{s.name}:{s.line}"
                for s in syms[:18]
            )
            if len(syms) > 18:
                compact += f" (+{len(syms) - 18} more)"
            lines.append(f"- {rel}: {compact}")
        else:
            lines.append(f"- {rel}")

    if total_files > len(selected):
        lines.append(f"... ({total_files - len(selected)} additional files omitted)")

    return {
        "root": str(root),
        "total_code_files": total_files,
        "mapped_files": len(selected),
        "summary": "\n".join(lines),
        "files": entries,
    }


def find_symbol(
    query: str,
    root_path: str | Path,
    *,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Find class/function/method definitions matching ``query`` (case-insensitive substring)."""
    needle = query.strip().lower()
    if not needle:
        return []
    root = Path(root_path).resolve()
    clamped = max(1, min(int(limit), 100))
    matches: list[tuple[int, dict[str, Any]]] = []
    for file_path in _iter_code_files(root):
        for sym in extract_file_symbols(file_path, root=root):
            lname = sym.name.lower()
            full = f"{sym.parent}.{sym.name}".lower() if sym.parent else lname
            if lname == needle or full == needle:
                matches.append((0, sym.to_dict()))
            elif lname.startswith(needle):
                matches.append((1, sym.to_dict()))
            elif needle in full:
                matches.append((2, sym.to_dict()))
    matches.sort(key=lambda item: (item[0], item[1]["file"], item[1]["line"]))
    return [item[1] for item in matches[:clamped]]


def search_code(
    pattern: str,
    root_path: str | Path,
    *,
    file_glob: str | None = None,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Search code files using a regex (falling back to literal substring)."""
    if not pattern.strip():
        return []
    root = Path(root_path).resolve()
    clamped = max(1, min(int(limit), 150))
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error:
        regex = re.compile(re.escape(pattern), re.IGNORECASE)

    results: list[dict[str, Any]] = []
    for file_path in _iter_code_files(root):
        rel = str(file_path.relative_to(root)).replace("\\", "/")
        if file_glob and not fnmatch.fnmatch(rel, file_glob) and not fnmatch.fnmatch(
            file_path.name, file_glob
        ):
            continue
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                results.append(
                    {
                        "file": rel,
                        "line": line_no,
                        "text": line.strip()[:240],
                    }
                )
                if len(results) >= clamped:
                    return results
    return results


def file_outline(file_path: str | Path) -> dict[str, Any]:
    """Return a detailed symbol outline of a single source file."""
    path = Path(file_path).resolve()
    if not path.is_file():
        return {"error": f"File not found: {file_path}", "symbols": []}
    syms = extract_file_symbols(path)
    return {
        "file": str(path),
        "symbol_count": len(syms),
        "symbols": [s.to_dict() for s in syms],
    }
