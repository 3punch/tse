"""Shared pytest configuration.

Two responsibilities:

1. The `realdata` skip rule (unchanged): tests that need the gitignored local
   research data dump are skipped with an explicit reason on a fresh clone.
2. A process-wide safety guard that makes accidental access to production
   resources fail fast instead of silently succeeding.

The guard is installed in ``pytest_configure`` -- before collection, therefore
before test modules are imported -- and removed in ``pytest_unconfigure``. It is
a tripwire over the access paths this repository actually uses, not a sandbox:
see LIMITATIONS at the end of this file for what it does not cover.
"""

from __future__ import annotations

import builtins
import io
import ipaddress
import os
import re
import socket
import sqlite3
import sys
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DATA = (
    "data/processed/panel_v2.parquet",
    "data/raw/gold_daily.csv",
    "data/processed/oos_proba_h3.parquet",
    "live/paper.db",
)


def pytest_collection_modifyitems(config, items):
    missing = [p for p in REQUIRED_DATA if not (ROOT / p).exists()]
    if not missing:
        return
    skip = pytest.mark.skip(reason="requires local research data: " + ", ".join(missing))
    for item in items:
        if "realdata" in item.keywords:
            item.add_marker(skip)


# ===========================================================================
# Safety guard
# ===========================================================================
class SafetyViolation(RuntimeError):
    """A test reached a protected production resource."""


PROTECTED_DB = (
    ROOT / "live" / "paper.db",
    ROOT / "runtime_db" / "paper.db",
)

# The single approved exception. tests/test_live_workbench.py reads the host book
# through an enforced `mode=ro` URI to assert on real candles. Nothing else may
# open a protected database, and `mode=ro` on any other protected file is still
# refused -- a read-only URI is not a general licence.
APPROVED_READONLY_DB = (
    ROOT / "live" / "paper.db",
    # The deployed book. `docs/DOCKER.md` copies live/paper.db here at build
    # time, and live/config.py reads TSE_DB_PATH -> runtime_db/paper.db in the
    # container, so realdata tests that approve only the source path fail on a
    # correctly-deployed checkout. Still `mode=ro` only.
    ROOT / "runtime_db" / "paper.db",
)

PROTECTED_WRITE_DIRS = (
    ROOT / "configs",
    ROOT / "runtime_config",
    ROOT / "runtime_db",
    ROOT / "models",
    ROOT / "data",
    ROOT / "reports",
)

_DB_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
_WRITE_MODE_CHARS = frozenset("wax+")
_LOOPBACK_NAMES = frozenset({"", "localhost", "localhost.localdomain", "0.0.0.0"})
_DRIVE_RE = re.compile(r"^/[A-Za-z]:")


def _norm(path: Path) -> str:
    """Case-normalised string form, so Windows comparisons are stable."""
    return os.path.normcase(str(path))


_PROTECTED_DB_NORM: tuple[str, ...] = tuple(
    _norm(sidecar)
    for db in PROTECTED_DB
    for sidecar in (db, *(db.with_name(db.name + s) for s in _DB_SIDECAR_SUFFIXES))
)
_APPROVED_READONLY_NORM: tuple[str, ...] = tuple(_norm(p) for p in APPROVED_READONLY_DB)
_PROTECTED_WRITE_NORM: tuple[str, ...] = tuple(_norm(p) for p in PROTECTED_WRITE_DIRS)


def _canonical(path: object) -> Path | None:
    """Resolve a filesystem argument, or return None if it is not a path.

    ``resolve()`` collapses ``..`` and follows symlinks, so traversal and a
    symlinked alias of a protected file both land on the real target. Integer
    file descriptors and other exotic objects are not paths and are ignored.
    """
    if isinstance(path, int):
        return None
    try:
        raw = os.fspath(path)
    except TypeError:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode()
        except UnicodeDecodeError:
            return None
    try:
        return Path(raw).resolve()
    except (OSError, ValueError):
        return None


def write_denial(path: object) -> str | None:
    """Return the canonical path when writing to it is refused, else None."""
    target = _canonical(path)
    if target is None:
        return None
    key = _norm(target)
    for root in _PROTECTED_WRITE_NORM:
        if key == root or key.startswith(root + os.sep):
            return str(target)
    if key in _PROTECTED_DB_NORM:
        return str(target)
    return None


def _split_sqlite_uri(database: str) -> tuple[str, str | None]:
    """Split ``file:...?...`` into (filesystem path, ``mode`` option)."""
    body = database[len("file:"):]
    path_part, _, query = body.partition("?")
    mode = None
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        if key == "mode":
            mode = value.lower()
    path_part = re.sub(r"^/+", "/", unquote(path_part))
    if _DRIVE_RE.match(path_part):
        path_part = path_part[1:]
    return path_part, mode


def db_denial(database: object, uri: bool = False) -> str | None:
    """Return the canonical path when opening this database is refused."""
    if isinstance(database, Path):
        database = str(database)
    if isinstance(database, bytes):
        try:
            database = database.decode()
        except UnicodeDecodeError:
            return None
    if not isinstance(database, str):
        return None                       # a file descriptor, not a path
    if database in ("", ":memory:"):
        return None
    mode = None
    if uri and database.startswith("file:"):
        database, mode = _split_sqlite_uri(database)
    target = _canonical(database)
    if target is None:
        return None
    key = _norm(target)
    if key not in _PROTECTED_DB_NORM:
        return None
    if mode == "ro" and key in _APPROVED_READONLY_NORM:
        return None
    return str(target)


def net_denial(host: object) -> str | None:
    """Return the host when connecting to it is refused, else None."""
    if host is None:
        return None
    if isinstance(host, bytes):
        try:
            host = host.decode()
        except UnicodeDecodeError:
            return "?"
    if not isinstance(host, str):
        return "?"
    name = host.strip("[]").lower()
    if name in _LOOPBACK_NAMES:
        return None
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return name                       # a hostname: refused before any DNS query
    if address.is_loopback or address.is_unspecified:
        return None
    return name


def _db_message(path: str, uri: bool) -> str:
    return (
        "Refusing to open a protected production database from a test.\n"
        f"  path:      {path}\n"
        f"  operation: sqlite3.connect(..., uri={uri})\n"
        "  why:       it is the paper-trading book. A test that opens it can\n"
        "             append quotes, decisions or orders, and even a read-write\n"
        "             handle applies journal-mode and schema migrations.\n"
        "  instead:   build the schema in a temporary file --\n"
        "             db.init(tmp_path / 'paper.db') -- or use ':memory:'.\n"
        "             The only approved read is an enforced read-only URI\n"
        "             (mode=ro) on live/paper.db, used by test_live_workbench.py."
    )


def _write_message(path: str, operation: str) -> str:
    return (
        "Refusing to write to a protected production location from a test.\n"
        f"  path:      {path}\n"
        f"  operation: {operation}\n"
        "  why:       the repository's config, data, models and reports are\n"
        "             production state. A test that writes them corrupts the\n"
        "             workbench even when its assertions pass.\n"
        "  instead:   write under tmp_path and point the module at it, e.g.\n"
        "             monkeypatch.setattr(strategies, 'SETTINGS_PATH',\n"
        "             tmp_path / 'user_settings.json')."
    )


def _net_message(host: str, operation: str) -> str:
    return (
        "Refusing external network access from a test.\n"
        f"  host:      {host}\n"
        f"  operation: {operation}\n"
        "  why:       tests must not reach TSETMC, Telegram, RSS or Ollama.\n"
        "             A live call makes results depend on a remote service and\n"
        "             writes real market data into the paper book.\n"
        "  instead:   patch the boundary (e.g. tsetmc.snapshot) or use a local\n"
        "             fake. Loopback (127.0.0.0/8, ::1, localhost) is permitted."
    )


def _guarded_connect(original):
    def connect(database, *args, **kwargs):
        uri = bool(kwargs.get("uri", False))
        denial = db_denial(database, uri)
        if denial is not None:
            raise SafetyViolation(_db_message(denial, uri))
        return original(database, *args, **kwargs)

    return connect


def _guarded_open(original):
    def guarded_open(file, mode="r", *args, **kwargs):
        if isinstance(mode, str) and _WRITE_MODE_CHARS.intersection(mode):
            denial = write_denial(file)
            if denial is not None:
                raise SafetyViolation(_write_message(denial, f"open(..., {mode!r})"))
        return original(file, mode, *args, **kwargs)

    return guarded_open


def _guarded_replace(original):
    def guarded_replace(src, dst, *args, **kwargs):
        for candidate in (src, dst):
            denial = write_denial(candidate)
            if denial is not None:
                raise SafetyViolation(_write_message(denial, "os.replace(...)"))
        return original(src, dst, *args, **kwargs)

    return guarded_replace


def _guarded_rename(original):
    def guarded_rename(src, dst, *args, **kwargs):
        for candidate in (src, dst):
            denial = write_denial(candidate)
            if denial is not None:
                raise SafetyViolation(_write_message(denial, "os.rename(...)"))
        return original(src, dst, *args, **kwargs)

    return guarded_rename


def _host_of(address: object) -> object:
    if isinstance(address, (tuple, list)) and address:
        return address[0]
    return address


def _guarded_create_connection(original):
    def create_connection(address, *args, **kwargs):
        denial = net_denial(_host_of(address))
        if denial is not None:
            raise SafetyViolation(_net_message(denial, "socket.create_connection"))
        return original(address, *args, **kwargs)

    return create_connection


def _guarded_getaddrinfo(original):
    def getaddrinfo(host, port, *args, **kwargs):
        denial = net_denial(host)
        if denial is not None:
            raise SafetyViolation(_net_message(denial, "socket.getaddrinfo"))
        return original(host, port, *args, **kwargs)

    return getaddrinfo


def _check_sockaddr(sock, address, label: str) -> None:
    if getattr(sock, "family", None) not in (socket.AF_INET, socket.AF_INET6):
        return                            # AF_UNIX carries a path, not a host
    denial = net_denial(_host_of(address))
    if denial is not None:
        raise SafetyViolation(_net_message(denial, label))


def _guarded_sock_connect(original):
    def connect(self, address, *args, **kwargs):
        _check_sockaddr(self, address, "socket.connect")
        return original(self, address, *args, **kwargs)

    return connect


def _guarded_sock_connect_ex(original):
    def connect_ex(self, address, *args, **kwargs):
        _check_sockaddr(self, address, "socket.connect_ex")
        return original(self, address, *args, **kwargs)

    return connect_ex


def _guarded_engine_loop(_original):
    def loop(*args, **kwargs):
        raise SafetyViolation(
            "engine.loop() was called during a test.\n"
            "  why:       it starts the trading cycle, which polls TSETMC and\n"
            "             writes quotes and decisions into the paper book.\n"
            "  instead:   call engine.cycle(...) directly against a temp DB, as\n"
            "             tests/test_engine_llm.py does."
        )

    return loop


def _guarded_snapshot(_original):
    def snapshot(*args, **kwargs):
        raise SafetyViolation(
            "tsetmc.snapshot() was called during a test.\n"
            "  why:       it performs a live HTTP request to the exchange.\n"
            "  instead:   patch it with a fixed row list, as\n"
            "             tests/test_engine_llm.py and tests/test_live_workbench.py do."
        )

    return snapshot


class _SafetyGuard:
    """One owner for every process-wide patch.

    ``install()`` is idempotent and rolls back a partial installation;
    ``uninstall()`` restores exactly the objects it replaced, and only once.
    """

    def __init__(self) -> None:
        self.violation = SafetyViolation
        # The three decision functions, exposed so tests can assert a narrow
        # classification without performing the I/O the guard exists to block.
        self.db_denial = db_denial
        self.write_denial = write_denial
        self.net_denial = net_denial
        self.installed = False
        self.originals: dict[str, object] = {}
        self._saved: list[tuple[object, str, object]] = []

    def _patch(self, owner: object, name: str, factory) -> None:
        original = getattr(owner, name)
        key = f"{getattr(owner, '__name__', owner)}.{name}"
        self.originals.setdefault(key, original)
        self._saved.append((owner, name, original))
        setattr(owner, name, factory(original))

    def install(self) -> None:
        if self.installed:
            return
        try:
            self._patch(sqlite3, "connect", _guarded_connect)
            self._patch(builtins, "open", _guarded_open)
            self._patch(io, "open", _guarded_open)
            self._patch(os, "replace", _guarded_replace)
            self._patch(os, "rename", _guarded_rename)
            self._patch(socket, "create_connection", _guarded_create_connection)
            self._patch(socket.socket, "connect", _guarded_sock_connect)
            self._patch(socket.socket, "connect_ex", _guarded_sock_connect_ex)
            self._patch(socket, "getaddrinfo", _guarded_getaddrinfo)
            from live import engine
            from live.sources import tsetmc

            self._patch(engine, "loop", _guarded_engine_loop)
            self._patch(tsetmc, "snapshot", _guarded_snapshot)
        except BaseException:
            self.uninstall()
            raise
        self.installed = True

    def uninstall(self) -> None:
        while self._saved:
            owner, name, original = self._saved.pop()
            setattr(owner, name, original)
        self.installed = False


_GUARD = _SafetyGuard()


def pytest_configure(config):
    import tempfile
    os.environ.setdefault(
        "TSE_SESSION_SECRET_PATH",
        str(Path(tempfile.gettempdir()) / "tse_pytest_session_secret"),
    )
    os.environ.setdefault(
        "TSE_USERS_DB_PATH",
        str(Path(tempfile.gettempdir()) / "tse_pytest_users.db"),
    )
    _GUARD.install()


def pytest_unconfigure(config):
    _GUARD.uninstall()


@pytest.fixture(scope="session")
def safety_guard():
    """The live guard, so tests can exercise its real decisions and lifecycle."""
    return _GUARD


_PRISTINE_SCORE_CACHE = {"ts": 0.0, "df": None, "name": None, "threshold": None, "key": None}


@pytest.fixture(autouse=True)
def _pristine_score_cache():
    """Reset the one global cache with a demonstrated cross-test leak.

    ``api._score_cache`` is process-global and keyed on (scorer, quantile), so a
    score computed against one test's temporary database was served to the next
    test that happened to use the same key (observed in Phase 2D-1). The cache is
    restored to its import-time value before and after each test rather than
    being replaced, so module-scoped fixtures holding a reference keep working.

    Deliberately NOT reset here: api._stop / _worker / _startup (only written by
    the lifespan, which the guard prevents), scorer._verify_cache (owned by the
    autouse fixture in test_model_contract.py), engine._state (observability
    only, no assertion depends on it), and benchmark._data (an lru_cache with no
    arguments that always reads the same real files).
    """
    module = sys.modules.get("live.api")
    if module is None:
        yield
        return
    cache = module._score_cache
    cache.clear()
    cache.update(_PRISTINE_SCORE_CACHE)
    try:
        yield
    finally:
        cache.clear()
        cache.update(_PRISTINE_SCORE_CACHE)


# ===========================================================================
# LIMITATIONS -- what this guard does NOT cover
# ===========================================================================
# A function captured before install() (``from sqlite3 import connect``) keeps
# pointing at the original. Direct use of the C modules (``_sqlite3.connect``,
# ``_io.open``) bypasses the Python-level wrappers. ``os.open`` and other
# low-level descriptor APIs are not intercepted. pyarrow/pandas write parquet in
# C++, so ``df.to_parquet(<protected>)`` is caught only at a later ``os.replace``
# -- the temporary file has already been written by then. Hardlinks to a
# protected file are indistinguishable by path. Subprocesses are a separate
# process: the sandbox worker is isolated with ``-I -S`` and a scrubbed
# environment, but it is not covered by this guard. This is a tripwire over the
# paths this repository uses, not a sandbox.
