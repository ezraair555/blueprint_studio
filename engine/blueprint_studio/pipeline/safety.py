"""Security hardening for user-authored pipeline SQL and Python nodes.

Three threats are addressed here:

1. ``transform.sql`` / ``transform.filter`` / ``transform.select`` nodes run
   caller-supplied SQL. DuckDB ships with ``enable_external_access=true``,
   which lets a single statement read or write *any* file the server user can
   touch (``read_text('/etc/passwd')``, ``COPY (...) TO '/tmp/x'``, ``ATTACH``).
   :func:`harden_duckdb_connection` turns that off and pins the workspace as
   the only readable/writable directory, then locks the configuration so the
   connection itself cannot re-open access.

2. Polymorphic ``(().__class__.__base__.__subclasses__())`` walk can recover
   the real ``__builtins__`` from any object graph, so the caller's Python
   transform code must not be able to reach one.

3. Unbounded ``while True:`` in a user transform would pin a request thread
   forever. :func:`run_with_timeout` enforces a wall-clock ceiling.

Enabled by default. Set ``BLUEPRINT_STUDIO_ALLOW_USER_CODE=1`` to restore the
legacy (unrestricted) behaviour for a trusted local install.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import os
import string
import sys
import threading
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Toggle
# ---------------------------------------------------------------------------

#: ``"1"``/``"true"``/``"yes"`` re-enables unrestricted user code execution.
ALLOW_USER_CODE_ENV = "BLUEPRINT_STUDIO_ALLOW_USER_CODE"

#: Wall-clock ceiling for a single user Python transform, in seconds.
DEFAULT_TRANSFORM_TIMEOUT_S = 60.0

#: Names a user transform may import. Everything else is rejected.
ALLOWED_IMPORT_MODULES = frozenset(
    {
        "math",
        "statistics",
        "datetime",
        "json",
        "re",
        "itertools",
        "functools",
        "collections",
        "decimal",
        "random",
        "string",
        "typing",
        "numpy",
        "pandas",
    }
)

#: Attribute names that leak the interpreter object graph.
_FORBIDDEN_ATTRS = frozenset(
    {
        "__class__",
        "__bases__",
        "__base__",
        "__subclasses__",
        "__globals__",
        "__builtins__",
        "__code__",
        "__closure__",
        "__dict__",
        "__mro__",
        "__init_subclass__",
        "__reduce__",
        "__reduce_ex__",
        "f_globals",
        "f_locals",
        "f_builtins",
        "gi_frame",
        "cr_frame",
        "tb_frame",
    }
)

#: Forbidden builtins inside a user transform. ``getattr``/``setattr`` are
#: blocked outright because ``getattr(df, '__class__')`` sidesteps the
#: attribute rule below; direct attribute access is always available.
_FORBIDDEN_CALLS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "breakpoint",
        "input",
        "open",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "memoryview",
        "help",
        "id",
    }
)

#: Pandas/numpy methods that internally call ``eval`` on user text and so
#: re-open the arbitrary-code hole this module exists to close.
_FORBIDDEN_METHOD_CALLS = frozenset(
    {
        "eval",
        "query",
        "format_map",
        "Formatter",
        # Pandas / numpy host I/O, SQL, and pickle deserialization
        "read_csv",
        "read_table",
        "read_fwf",
        "read_clipboard",
        "read_excel",
        "read_json",
        "read_html",
        "read_xml",
        "read_hdf",
        "read_feather",
        "read_parquet",
        "read_orc",
        "read_sas",
        "read_spss",
        "read_sql",
        "read_sql_table",
        "read_sql_query",
        "read_gbq",
        "read_stata",
        "read_pickle",
        "to_csv",
        "to_excel",
        "to_json",
        "to_html",
        "to_xml",
        "to_hdf",
        "to_feather",
        "to_parquet",
        "to_orc",
        "to_sql",
        "to_gbq",
        "to_stata",
        "to_pickle",
        "to_clipboard",
        "to_markdown",
        "to_latex",
        "ExcelFile",
        "ExcelWriter",
        "HDFStore",
        "load",
        "save",
        "savez",
        "savez_compressed",
        "loadtxt",
        "savetxt",
        "genfromtxt",
        "fromfile",
        "tofile",
        "memmap",
        "dump",
    }
)

#: Modules a user transform must never reach, even indirectly.
_FORBIDDEN_MODULES = (
    "os",
    "sys",
    "subprocess",
    "socket",
    "shutil",
    "pathlib",
    "importlib",
    "builtins",
    "ctypes",
    "webbrowser",
    "http",
    "urllib",
    "pickle",
    "marshal",
    "code",
    "codeop",
    "runpy",
    "pty",
    "fcntl",
    "resource",
    "signal",
    "multiprocessing",
    "threading",
    "asyncio",
)

_SAFE_BUILTIN_NAMES = (
    "abs",
    "all",
    "any",
    "bool",
    "bytes",
    "callable",
    "chr",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "float",
    "format",
    "frozenset",
    "getattr",
    "hasattr",
    "hash",
    "hex",
    "int",
    "isinstance",
    "issubclass",
    "iter",
    "len",
    "list",
    "map",
    "max",
    "min",
    "next",
    "object",
    "oct",
    "ord",
    "pow",
    "print",
    "range",
    "repr",
    "reversed",
    "round",
    "set",
    "slice",
    "sorted",
    "str",
    "sum",
    "tuple",
    "type",
    "zip",
    "True",
    "False",
    "None",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "ZeroDivisionError",
    "Exception",
)


class UnsafeUserCodeError(ValueError):
    """Raised when a user transform is rejected by static analysis."""


class TransformTimeoutError(TimeoutError):
    """Raised when a user transform exceeds its wall-clock budget."""


def allow_user_code() -> bool:
    """True when unrestricted user code execution is explicitly enabled."""
    return os.environ.get(ALLOW_USER_CODE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# DuckDB hardening
# ---------------------------------------------------------------------------


#: Bound on how deep the workspace symlink scan walks.
_SYMLINK_SCAN_DEPTH = 3

_SKIP_SYMLINK_DIRS = frozenset({'__pycache__', 'node_modules', 'venv', 'env'})

#: Bound on how many symlink targets are whitelisted.
_SYMLINK_SCAN_LIMIT = 200


def symlink_targets(root: str | Path) -> list[str]:
    """Resolved targets of symlinks inside ``root``, for the DuckDB allow-list.

    Blueprint Studio deliberately supports a workspace link such as
    ``workspace/data`` pointing at a data directory elsewhere on the host, and
    its own containment check treats that as in-bounds. DuckDB compares resolved
    real paths, so those targets must be named explicitly or the lockdown below
    would break a documented feature.

    Only symlinks that already exist in the workspace are honoured, so a caller
    cannot use this to reach a directory the operator has not linked in.
    """
    base = Path(root).expanduser().resolve()
    out: list[str] = []
    seen: set[str] = set()
    stack: list[tuple[Path, int]] = [(base, 0)]
    while stack and len(out) < _SYMLINK_SCAN_LIMIT:
        current, depth = stack.pop()
        if depth >= _SYMLINK_SCAN_DEPTH:
            continue
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in _SKIP_SYMLINK_DIRS:
                continue
            if not entry.is_symlink():
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), depth + 1))
                continue
            try:
                resolved = Path(entry.path).resolve()
            except OSError:
                continue
            key = str(resolved)
            if key in seen or resolved == base:
                continue
            seen.add(key)
            out.append(key)
            if resolved.is_dir():
                stack.append((resolved, depth + 1))
    return out


def harden_duckdb_connection(
    con: Any,
    base_dir: str | Path,
    *,
    allow_symlinks: bool = True,
) -> None:
    """Restrict ``con`` to the workspace and lock its configuration.

    ``allowed_directories`` is applied *before* ``enable_external_access`` is
    disabled, because the setting is blocked afterwards. Workspace symlink
    targets are included so the documented ``workspace/data`` pattern keeps
    working; every other path on the host stays unreachable.
    """
    root = Path(base_dir).expanduser().resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    allowed = [str(root), *(symlink_targets(root) if allow_symlinks else [])]
    con.execute("SET allowed_directories = ?", [allowed])
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")


def harden_file_connection_kwargs() -> dict[str, str]:
    """Connection config for the secondary DuckDB connections pipeline nodes open.

    ``extract.duckdb`` (read-only) and ``load.write_duckdb`` each open their own
    connection, which does not inherit the main connection's lockdown — so the
    config must be passed at connect time.
    """
    return {
        "enable_external_access": "false",
        "lock_configuration": "true",
    }


# ---------------------------------------------------------------------------
# Python transform sandbox
# ---------------------------------------------------------------------------


class _SandboxVisitor(ast.NodeVisitor):
    """Reject constructs that escape a restricted namespace."""

    def __init__(self) -> None:
        self.imports: set[str] = set()

    def visit_Import(self, node: ast.Import) -> None:  # noqa: N802
        for alias in node.names:
            self._check_module(alias.name, node.lineno)
            self.imports.add(alias.name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # noqa: N802
        if node.level:
            raise UnsafeUserCodeError(
                f"line {node.lineno}: relative imports are not permitted in a python transform"
            )
        mod = node.module or ""
        self._check_module(mod, node.lineno)
        for alias in node.names:
            if alias.name == "*":
                raise UnsafeUserCodeError(
                    f"line {node.lineno}: wildcard imports are not permitted in a python transform"
                )
            if (
                alias.name in _FORBIDDEN_CALLS
                or alias.name in _FORBIDDEN_ATTRS
                or alias.name in _FORBIDDEN_METHOD_CALLS
                or (alias.name.startswith("__") and alias.name.endswith("__"))
            ):
                raise UnsafeUserCodeError(
                    f"line {node.lineno}: importing {alias.name!r} is not permitted in a python transform"
                )
        self.imports.add(mod.split(".")[0])

    def _check_module(self, name: str, lineno: int) -> None:
        root = name.split(".")[0]
        if root in _FORBIDDEN_MODULES:
            raise UnsafeUserCodeError(
                f"line {lineno}: importing {name!r} is not permitted in a python transform"
            )
        if root not in ALLOWED_IMPORT_MODULES:
            raise UnsafeUserCodeError(
                f"line {lineno}: importing {name!r} is not permitted in a python transform "
                f"(allowed: {', '.join(sorted(ALLOWED_IMPORT_MODULES))})"
            )

    def visit_Attribute(self, node: ast.Attribute) -> None:  # noqa: N802
        attr = node.attr
        if attr.startswith("__") and attr.endswith("__"):
            # Blanket dunder block: every known sandbox escape walks the
            # interpreter object graph through one of these.
            raise UnsafeUserCodeError(
                f"line {node.lineno}: dunder attribute {attr!r} is not permitted in a python transform"
            )
        if attr in _FORBIDDEN_ATTRS or attr in _FORBIDDEN_METHOD_CALLS or attr == "format":
            raise UnsafeUserCodeError(
                f"line {node.lineno}: attribute {attr!r} is not permitted in a python transform"
            )
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        if isinstance(node.ctx, ast.Load) and node.id in ("__builtins__", "__import__"):
            raise UnsafeUserCodeError(
                f"line {node.lineno}: {node.id!r} is not permitted in a python transform"
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        func = node.func
        if isinstance(func, ast.Name) and func.id in _FORBIDDEN_CALLS:
            raise UnsafeUserCodeError(
                f"line {node.lineno}: calling {func.id}() is not permitted in a python transform"
            )
        if isinstance(func, ast.Attribute) and func.attr == "format":
            if not (isinstance(func.value, ast.Constant) and isinstance(func.value.value, str)):
                raise UnsafeUserCodeError(
                    f"line {node.lineno}: .format() is only permitted on string literals in a python transform"
                )
            try:
                for _, field_name, _, _ in string.Formatter().parse(func.value.value):
                    if field_name and any(ch in field_name for ch in (".", "[", "]", "__")):
                        raise UnsafeUserCodeError(
                            f"line {node.lineno}: format field {field_name!r} is not permitted in a python transform"
                        )
            except ValueError as exc:
                raise UnsafeUserCodeError(f"line {node.lineno}: invalid format string: {exc}") from exc
            for arg in node.args:
                self.visit(arg)
            for kw in node.keywords:
                self.visit(kw)
            return
        if isinstance(func, ast.Attribute) and func.attr in _FORBIDDEN_METHOD_CALLS:
            raise UnsafeUserCodeError(
                f"line {node.lineno}: method .{func.attr}() is not permitted in a python transform"
            )
        self.generic_visit(node)


def validate_user_code(source: str, node_name: str = "python transform") -> ast.Module:
    """Parse ``source`` and reject anything that could escape the sandbox.

    Raises :class:`UnsafeUserCodeError` with a line number so the UI can point
    the user at the offending statement.
    """
    try:
        tree = ast.parse(source, filename=f"<{node_name}>", mode="exec")
    except SyntaxError as exc:
        raise ValueError(f"Python transform {node_name!r} has a syntax error: {exc}") from exc
    _SandboxVisitor().visit(tree)
    if not any(isinstance(n, ast.FunctionDef) and n.name == "transform" for n in tree.body):
        raise ValueError(
            f"Python transform {node_name!r} must define 'def transform(df, params): ...'"
        )
    return tree


def build_restricted_builtins() -> dict[str, Any]:
    """Return a ``__builtins__`` mapping without import, eval, or file access."""
    out: dict[str, Any] = {}
    for name in _SAFE_BUILTIN_NAMES:
        value = getattr(builtins, name, None)
        if value is not None or name in ("True", "False", "None"):
            out[name] = value
    out["__import__"] = _restricted_import
    out["__name__"] = "blueprint_transform"
    return out


def _restricted_import(name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0) -> Any:
    """``__import__`` replacement that honours :data:`ALLOWED_IMPORT_MODULES`."""
    if level:
        raise UnsafeUserCodeError("Relative imports are not permitted in a python transform")
    root = str(name).split(".")[0]
    if root in _FORBIDDEN_MODULES or root not in ALLOWED_IMPORT_MODULES:
        raise UnsafeUserCodeError(
            f"importing {name!r} is not permitted in a python transform "
            f"(allowed: {', '.join(sorted(ALLOWED_IMPORT_MODULES))})"
        )
    return builtins.__import__(name, globals, locals, fromlist, level)


_SANDBOXED_THREADS: set[int] = set()
_AUDIT_LOCK = threading.Lock()
_AUDIT_INSTALLED = False

_BLOCKED_AUDIT_EXACT = frozenset({"open", "compile", "code.__new__", "sys.addaudithook"})
_BLOCKED_AUDIT_PREFIXES = (
    "os.",
    "posix.",
    "nt.",
    "subprocess.",
    "socket.",
    "urllib.",
    "http.",
    "ctypes.",
    "shutil.",
    "pickle.",
    "marshal.",
    "webbrowser.",
    "fcntl.",
    "pty.",
    "sqlite3.",
    "tempfile.",
    "gc.",
    "winreg.",
    "ftplib.",
    "smtplib.",
    "imaplib.",
    "poplib.",
    "telnetlib.",
    "ssl.",
)


def _sandbox_audit_hook(event: str, args: Any) -> None:
    if threading.get_ident() not in _SANDBOXED_THREADS:
        return
    if event in _BLOCKED_AUDIT_EXACT or event.startswith(_BLOCKED_AUDIT_PREFIXES):
        raise UnsafeUserCodeError(
            f"Runtime operation {event!r} is not permitted inside a python transform"
        )


def _ensure_audit_hook() -> None:
    global _AUDIT_INSTALLED
    if _AUDIT_INSTALLED:
        return
    with _AUDIT_LOCK:
        if not _AUDIT_INSTALLED:
            sys.addaudithook(_sandbox_audit_hook)
            _AUDIT_INSTALLED = True


def preimport_allowed_modules(tree: ast.Module) -> None:
    """Pre-import validated stdlib/numeric modules before enabling the thread audit hook."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in ALLOWED_IMPORT_MODULES:
                    importlib.import_module(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in ALLOWED_IMPORT_MODULES:
                importlib.import_module(node.module)


def run_with_timeout(
    fn: Any,
    args: tuple,
    kwargs: dict,
    timeout_s: float | None = None,
    *,
    sandbox: bool | None = None,
) -> Any:
    """Execute ``fn(*args, **kwargs)`` under a wall-clock ceiling.

    Uses a daemon thread so the calling request thread is released even if the
    user code has entered an uninterruptible loop. The worker thread is not
    killed — it is left to die with the process — but the request is freed and
    the caller sees a clear error instead of hanging.
    """
    budget = DEFAULT_TRANSFORM_TIMEOUT_S if timeout_s is None else float(timeout_s)
    use_sandbox = (not allow_user_code()) if sandbox is None else bool(sandbox)
    if use_sandbox:
        _ensure_audit_hook()
    if budget <= 0 and not use_sandbox:
        return fn(*args, **kwargs)

    box: dict[str, Any] = {}

    def _target() -> None:
        tid = threading.get_ident()
        if use_sandbox:
            _SANDBOXED_THREADS.add(tid)
        try:
            box["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - forwarded to the caller
            box["error"] = exc
        finally:
            if use_sandbox:
                _SANDBOXED_THREADS.discard(tid)

    worker = threading.Thread(target=_target, name="bp-user-transform", daemon=True)
    worker.start()
    worker.join(budget)
    if worker.is_alive():
        raise TransformTimeoutError(
            f"Python transform exceeded the {budget:g}s time limit and was abandoned. "
            "Remove infinite loops or unbounded work from the transform."
        )
    if "error" in box:
        raise box["error"]
    return box.get("value")
