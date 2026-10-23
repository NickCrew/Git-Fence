"""Transaction boundary for Git operations.

Commit and patch operations prepare an isolated index, create an ordinary
commit object, then publish it with an exact ref compare-and-swap. The active
index is reconciled only while this tool owns Git's index lock. Git's existing
``index.lock`` is never removed, renamed, overwritten, or retried through.
"""

from __future__ import annotations

import errno
import functools
import hashlib
import json
import os
import signal
import shutil
import socket
import stat
import tempfile
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    Set,
    Tuple,
    TypeVar,
    TypedDict,
    cast,
)

from .run import run_git

TRANSACTION_LOCK_SCHEMA_VERSION = 2
TRANSACTION_LOCK_SUFFIX = ".git-fence.lock"
TRANSACTION_JOURNAL_SUFFIX = ".git-fence-transaction.json"
TRANSACTION_JOURNAL_SCHEMA_VERSION = 2
MISSING_INDEX_FINGERPRINT = "missing"
_GIT_OWNED_INDEX_LOCK_NAME = "index.lock"
_OWNED_TRANSACTION_LOCKS: Dict[str, TransactionLockSnapshot] = {}
_CallableT = TypeVar("_CallableT", bound=Callable[..., Any])


class TransactionOutcome(str, Enum):
    """Terminal states for a git transaction."""

    COMMITTED = "committed"
    ROLLED_BACK = "rolled_back"
    RECOVERY_REQUIRED = "recovery_required"


@dataclass(frozen=True)
class TransactionResult:
    """Diagnostic result consumed by ``git_commit``.

    ``exit_code`` and ``message`` are suitable for the existing
    ``(exit_code, message)`` API.  ``outcome`` distinguishes a clean
    commit, a rollback that left the real index untouched, and a
    recovery-required case reserved for callers that cannot finish
    after ``HEAD`` has already advanced.
    """

    outcome: TransactionOutcome
    exit_code: int
    message: str
    tree_oid: str = ""


class TransactionLockPayload(TypedDict):
    """Owner metadata written into a transaction lock file."""

    schema_version: int
    pid: int
    hostname: str
    created_at: str
    repository_root: str
    active_index: str


class TransactionJournal(TypedDict):
    """Durable recovery metadata stored beside the active index."""

    schema_version: int
    transaction_id: str
    phase: str
    repository_root: str
    active_index: str
    starting_head: str
    starting_ref: str
    starting_fingerprint: str
    unrelated_staged_fingerprint: str
    intended_paths: List[str]
    commit_oid: str
    prepared_index: str
    reconcile_index: str
    reconcile_fingerprint: str


class OwnerLiveness(str, Enum):
    """Conservative liveness of a transaction lock owner PID."""

    ALIVE = "alive"
    DEAD = "dead"
    UNKNOWN = "unknown"


class TransactionInterrupted(RuntimeError):
    """Raised when a supported termination signal interrupts a transaction."""


@contextmanager
def transaction_signal_guard() -> Iterator[None]:
    """Convert supported process signals into structured transaction cleanup."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    supported = [signal.SIGINT, signal.SIGTERM]
    previous = {item: signal.getsignal(item) for item in supported}

    def _interrupt(signum: int, _frame: Any) -> None:
        raise TransactionInterrupted(f"transaction interrupted by signal {signum}")

    try:
        for item in supported:
            signal.signal(item, _interrupt)
        yield
    finally:
        for item, handler in previous.items():
            signal.signal(item, handler)


def signal_aware_transaction(function: _CallableT) -> _CallableT:
    """Wrap a transaction entry point with supported signal cleanup."""

    @functools.wraps(function)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        with transaction_signal_guard():
            return function(*args, **kwargs)

    return cast(_CallableT, _wrapped)


@dataclass(frozen=True)
class TransactionLockSnapshot:
    """Bytes and inode identity of a transaction lock at validation time."""

    st_dev: int
    st_ino: int
    data: bytes
    payload: TransactionLockPayload


# ---------------------------------------------------------------------------
# Mechanics
# ---------------------------------------------------------------------------


def _safe_unlink(path: Path) -> None:
    """Remove *path* unless it is Git's own ``index.lock``."""
    if path.name == _GIT_OWNED_INDEX_LOCK_NAME:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError:
        return


def transaction_lock_path(active_index: Path) -> Path:
    """Return the transaction lock path sitting beside *active_index*."""
    return active_index.with_name(active_index.name + TRANSACTION_LOCK_SUFFIX)


def transaction_journal_path(active_index: Path) -> Path:
    """Return the durable recovery journal path for *active_index*."""
    return active_index.with_name(active_index.name + TRANSACTION_JOURNAL_SUFFIX)


def _write_transaction_journal(
    path: Path,
    journal: TransactionJournal,
) -> Optional[str]:
    temp_path: Optional[Path] = None
    try:
        fd, raw_path = tempfile.mkstemp(
            prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        temp_path = Path(raw_path)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(journal, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
        if os.name != "nt":
            directory_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        return None
    except OSError as exc:
        return f"Failed to write transaction journal: {exc}"
    finally:
        if temp_path is not None:
            _safe_unlink(temp_path)


def _update_transaction_journal(
    path: Path,
    journal: TransactionJournal,
    *,
    phase: str,
    commit_oid: Optional[str] = None,
    prepared_index: Optional[Path] = None,
    reconcile_index: Optional[Path] = None,
    reconcile_fingerprint: Optional[str] = None,
) -> Optional[str]:
    journal["phase"] = phase
    if commit_oid is not None:
        journal["commit_oid"] = commit_oid
    if prepared_index is not None:
        journal["prepared_index"] = str(prepared_index)
    if reconcile_index is not None:
        journal["reconcile_index"] = str(reconcile_index)
    if reconcile_fingerprint is not None:
        journal["reconcile_fingerprint"] = reconcile_fingerprint
    return _write_transaction_journal(path, journal)


def load_transaction_journal(
    path: Path,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Load and validate a transaction recovery journal."""
    if path.is_symlink():
        return None, "Transaction recovery journal is a symlink; preserve it for inspection"
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"Transaction recovery journal is unreadable: {exc}"
    if not isinstance(raw, dict):
        return None, "Transaction recovery journal must contain an object"

    if raw.get("schema_version") == 3 and raw.get("operation") == "restore":
        from .restore import validate_restore_journal
        return validate_restore_journal(raw)

    string_fields = (
        "transaction_id",
        "phase",
        "repository_root",
        "active_index",
        "starting_head",
        "starting_ref",
        "starting_fingerprint",
        "unrelated_staged_fingerprint",
        "commit_oid",
        "prepared_index",
        "reconcile_index",
        "reconcile_fingerprint",
    )
    if raw.get("schema_version") != TRANSACTION_JOURNAL_SCHEMA_VERSION:
        return None, "Unsupported transaction recovery journal schema"
    if any(not isinstance(raw.get(field), str) for field in string_fields):
        return None, "Transaction recovery journal contains invalid string fields"
    intended_paths = raw.get("intended_paths")
    if not isinstance(intended_paths, list) or not all(
        isinstance(item, str) for item in intended_paths
    ):
        return None, "Transaction recovery journal contains invalid intended paths"
    if raw["phase"] not in {
        "preparing",
        "reconciling",
        "head_advanced",
        "verifying",
        "committed",
    }:
        return None, "Transaction recovery journal contains an invalid phase"
    return cast(TransactionJournal, raw), None


def isolated_git_env(index_path: Path) -> Dict[str, str]:
    """Environment overlay that points Git at *index_path*."""
    return {"GIT_INDEX_FILE": str(index_path)}


def literal_pathspec(repo_relative_path: str) -> str:
    """Wrap a repo-relative path so Git treats it as a literal pathspec."""
    return f":(literal){repo_relative_path}"


def resolve_active_index(
    repo_root: Path,
) -> Tuple[Optional[Path], Optional[str]]:
    """Resolve the active Git index and make the path absolute.

    Uses ``git rev-parse --git-path index``.  A relative result is
    interpreted relative to *repo_root*.
    """
    code, out, err = run_git(["rev-parse", "--git-path", "index"], repo_root)
    if code != 0:
        detail = (err or out or "failed to resolve index path").strip()
        return None, f"Failed to resolve git index: {detail}"
    raw = out.strip()
    if not raw:
        return None, "Failed to resolve git index: empty path"
    path = Path(raw)
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve(), None


def fingerprint_index(index_path: Path) -> str:
    """Return a content digest of *index_path*, or a sentinel if missing."""
    if not index_path.exists() or not index_path.is_file():
        return MISSING_INDEX_FINGERPRINT
    digest = hashlib.sha256()
    with index_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint_text(value: str) -> str:
    """Return a stable digest for Git output that may contain raw path bytes."""
    return hashlib.sha256(value.encode("utf-8", "surrogateescape")).hexdigest()


def _same_resolved_path(stored: str, current: Path) -> bool:
    try:
        return Path(stored).resolve() == current.resolve()
    except OSError:
        return False


def current_hostname() -> str:
    """Return the local hostname recorded in new transaction locks."""
    return socket.gethostname()


def _check_posix_pid_liveness(pid: int) -> OwnerLiveness:
    """Probe *pid* with the POSIX signal-zero existence check."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return OwnerLiveness.DEAD
    except PermissionError:
        return OwnerLiveness.ALIVE
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return OwnerLiveness.DEAD
        if exc.errno == errno.EPERM:
            return OwnerLiveness.ALIVE
        return OwnerLiveness.UNKNOWN
    return OwnerLiveness.ALIVE


def _load_windows_kernel32() -> Any:
    """Load the Win32 process and wait functions."""
    import ctypes

    return getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)


def _windows_last_error() -> int:
    """Return the calling thread's saved Win32 error code."""
    import ctypes

    return ctypes.get_last_error()


def _check_windows_pid_liveness(pid: int) -> OwnerLiveness:
    """Probe a Windows process handle without signalling the process."""
    import ctypes.wintypes as wintypes

    synchronize = 0x00100000
    wait_object_0 = 0x00000000
    wait_timeout = 0x00000102
    error_access_denied = 5
    error_invalid_parameter = 87

    if pid > 0xFFFFFFFF:
        return OwnerLiveness.UNKNOWN
    try:
        kernel32 = _load_windows_kernel32()
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(synchronize, False, pid)
    except (AttributeError, OSError):
        return OwnerLiveness.UNKNOWN

    if not handle:
        error = _windows_last_error()
        if error == error_invalid_parameter:
            return OwnerLiveness.DEAD
        if error == error_access_denied:
            return OwnerLiveness.ALIVE
        return OwnerLiveness.UNKNOWN

    try:
        wait_result = kernel32.WaitForSingleObject(handle, 0)
    except OSError:
        return OwnerLiveness.UNKNOWN
    finally:
        kernel32.CloseHandle(handle)

    if wait_result == wait_object_0:
        return OwnerLiveness.DEAD
    if wait_result == wait_timeout:
        return OwnerLiveness.ALIVE
    return OwnerLiveness.UNKNOWN


def check_pid_liveness(pid: int) -> OwnerLiveness:
    """Return whether *pid* is alive, dead, or unknown on this host.

    Windows process handles are waited without signalling.  POSIX uses the
    signal-zero existence probe.  Permission denial is treated as alive,
    process-not-found as dead, and any other error as unknown.
    """
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return OwnerLiveness.UNKNOWN
    if os.name == "nt":
        return _check_windows_pid_liveness(pid)
    return _check_posix_pid_liveness(pid)


def parse_transaction_lock_payload(raw: Any) -> Optional[TransactionLockPayload]:
    """Return a typed payload if *raw* matches the current lock schema."""
    if not isinstance(raw, dict):
        return None
    schema_version = raw.get("schema_version")
    pid = raw.get("pid")
    hostname = raw.get("hostname")
    created_at = raw.get("created_at")
    repository_root = raw.get("repository_root")
    active_index = raw.get("active_index")
    if schema_version != TRANSACTION_LOCK_SCHEMA_VERSION:
        return None
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if not isinstance(hostname, str) or not hostname.strip():
        return None
    if not isinstance(created_at, str) or not created_at.strip():
        return None
    if not isinstance(repository_root, str) or not repository_root:
        return None
    if not isinstance(active_index, str) or not active_index:
        return None
    return cast(
        TransactionLockPayload,
        {
            "schema_version": TRANSACTION_LOCK_SCHEMA_VERSION,
            "pid": pid,
            "hostname": hostname,
            "created_at": created_at,
            "repository_root": repository_root,
            "active_index": active_index,
        },
    )


def load_transaction_lock_payload(
    lock_path: Path,
) -> Tuple[Optional[TransactionLockPayload], Optional[str]]:
    """Read and validate transaction lock metadata from *lock_path*."""
    try:
        text = lock_path.read_text(encoding="utf-8")
        parsed: Any = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, f"Git Fence index lock metadata is malformed: {lock_path}"
    payload = parse_transaction_lock_payload(parsed)
    if payload is None:
        return None, f"Git Fence index lock metadata is malformed: {lock_path}"
    return payload, None


def _lock_payload(*, repo_root: Path, active_index: Path) -> TransactionLockPayload:
    return {
        "schema_version": TRANSACTION_LOCK_SCHEMA_VERSION,
        "pid": os.getpid(),
        "hostname": current_hostname(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "repository_root": str(repo_root),
        "active_index": str(active_index),
    }


def before_replace_transaction_lock(lock_path: Path) -> None:
    """Hook after lock validation, before the identity recheck and unlink.

    Production is a no-op.  Tests monkeypatch this to swap the lock file
    and assert replacement is refused.
    """
    del lock_path
    return None


def _read_transaction_lock_snapshot(
    lock_path: Path,
) -> Tuple[Optional[TransactionLockSnapshot], Optional[str]]:
    if lock_path.name == _GIT_OWNED_INDEX_LOCK_NAME:
        return None, "Refusing to replace Git's index.lock"
    try:
        info = lock_path.lstat()
    except OSError:
        return None, f"Git Fence index lock is not readable: {lock_path}"
    if not stat.S_ISREG(info.st_mode):
        return None, f"Git Fence index lock is not a regular file: {lock_path}"
    try:
        data = lock_path.read_bytes()
    except OSError:
        return None, f"Git Fence index lock is not readable: {lock_path}"
    try:
        parsed: Any = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, f"Git Fence index lock metadata is malformed: {lock_path}"
    payload = parse_transaction_lock_payload(parsed)
    if payload is None:
        return None, f"Git Fence index lock metadata is malformed: {lock_path}"
    return (
        TransactionLockSnapshot(
            st_dev=info.st_dev,
            st_ino=info.st_ino,
            data=data,
            payload=payload,
        ),
        None,
    )


def _snapshot_still_matches(lock_path: Path, snapshot: TransactionLockSnapshot) -> bool:
    try:
        info = lock_path.lstat()
        data = lock_path.read_bytes()
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    return (
        info.st_dev == snapshot.st_dev
        and info.st_ino == snapshot.st_ino
        and data == snapshot.data
    )


def _owner_replacement_error(
    payload: TransactionLockPayload,
    lock_path: Path,
) -> Optional[str]:
    if payload["hostname"] != current_hostname():
        return (
            "Git Fence index lock owner is on another host "
            f"(pid {payload['pid']}): {lock_path}"
        )
    liveness = check_pid_liveness(payload["pid"])
    if liveness is OwnerLiveness.ALIVE:
        return (
            "Git Fence index lock is held by a live process "
            f"(pid {payload['pid']}): {lock_path}"
        )
    if liveness is OwnerLiveness.UNKNOWN:
        return (
            "Cannot confirm transaction lock owner is dead "
            f"(pid {payload['pid']}): {lock_path}"
        )
    return None


def _try_exclusive_create(
    lock_path: Path,
    payload: TransactionLockPayload,
) -> Tuple[Optional[Path], Optional[str]]:
    claim_path: Optional[Path] = None
    try:
        data = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        fd, raw_claim = tempfile.mkstemp(
            prefix=f"{lock_path.name}.claim-", dir=str(lock_path.parent)
        )
        claim_path = Path(raw_claim)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(claim_path, lock_path)
        claim_path.unlink()
        claim_path = None
        if os.name != "nt":
            directory_fd = os.open(str(lock_path.parent), os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    except FileExistsError:
        return None, f"Git Fence index lock already held: {lock_path}"
    except OSError as exc:
        if exc.errno == errno.EEXIST:
            return None, f"Git Fence index lock already held: {lock_path}"
        return None, f"Failed to acquire Git Fence index lock: {exc}"
    finally:
        if claim_path is not None:
            _safe_unlink(claim_path)
    snapshot, snapshot_err = _read_transaction_lock_snapshot(lock_path)
    if snapshot_err or snapshot is None:
        _safe_unlink(lock_path)
        return None, snapshot_err or f"Failed to verify Git Fence index lock: {lock_path}"
    _OWNED_TRANSACTION_LOCKS[str(lock_path)] = snapshot
    return lock_path, None


def _cleanup_transaction_lock_claims(lock_path: Path, snapshot: TransactionLockSnapshot) -> None:
    """Remove abandoned acquisition links only when inode identity proves them."""
    for claim in lock_path.parent.glob(f"{lock_path.name}.claim-*"):
        try:
            info = claim.lstat()
            if (info.st_dev, info.st_ino) == (snapshot.st_dev, snapshot.st_ino):
                claim.unlink()
        except OSError:
            continue


def validate_replaceable_transaction_lock(
    lock_path: Path,
    *,
    repo_root: Path,
    active_index: Path,
) -> Optional[str]:
    """Return an error if *lock_path* must not be replaced.

    A replaceable lock is a regular file whose parsed metadata names
    this repository and active index, and whose same-host owner is
    confirmed dead.  Git's ``index.lock`` is never replaceable.
    """
    snapshot, err = _read_transaction_lock_snapshot(lock_path)
    if err or snapshot is None:
        return err or f"Git Fence index lock metadata is malformed: {lock_path}"
    return _replacement_validation_error(
        snapshot.payload,
        lock_path,
        repo_root=repo_root,
        active_index=active_index,
    )


def _replacement_validation_error(
    payload: TransactionLockPayload,
    lock_path: Path,
    *,
    repo_root: Path,
    active_index: Path,
) -> Optional[str]:
    if not _same_resolved_path(payload["repository_root"], repo_root):
        return f"Git Fence index lock does not match this repository: {lock_path}"
    if not _same_resolved_path(payload["active_index"], active_index):
        return f"Git Fence index lock does not match the active index: {lock_path}"
    return _owner_replacement_error(payload, lock_path)


def acquire_transaction_lock(
    *,
    repo_root: Path,
    active_index: Path,
    force: bool = False,
) -> Tuple[Optional[Path], Optional[str]]:
    """Create the transaction lock with ``O_CREAT|O_EXCL`` and write metadata.

    When *force* is true and a lock already exists, the existing file
    may be replaced only after it validates as a transaction lock for this
    repository and active index whose same-host owner is confirmed
    dead.  Git's ``index.lock`` is never touched.
    """
    lock_path = transaction_lock_path(active_index)
    payload = _lock_payload(repo_root=repo_root, active_index=active_index)
    created, err = _try_exclusive_create(lock_path, payload)
    if created is not None:
        return created, None
    if not force:
        return None, err or f"Git Fence index lock already held: {lock_path}"
    if err and "already held" not in err:
        return None, err

    snapshot, snap_err = _read_transaction_lock_snapshot(lock_path)
    if snap_err or snapshot is None:
        return None, snap_err or f"Git Fence index lock metadata is malformed: {lock_path}"
    replace_err = _replacement_validation_error(
        snapshot.payload,
        lock_path,
        repo_root=repo_root,
        active_index=active_index,
    )
    if replace_err:
        return None, replace_err

    before_replace_transaction_lock(lock_path)
    if not _snapshot_still_matches(lock_path, snapshot):
        return None, f"Git Fence index lock changed during recovery: {lock_path}"

    _cleanup_transaction_lock_claims(lock_path, snapshot)
    _safe_unlink(lock_path)
    created, err = _try_exclusive_create(lock_path, payload)
    if created is None:
        return None, err or f"Failed to acquire Git Fence index lock: {lock_path}"
    return created, None


def release_transaction_lock(lock_path: Path) -> None:
    """Remove only the unchanged transaction lock acquired by this process."""
    snapshot = _OWNED_TRANSACTION_LOCKS.pop(str(lock_path), None)
    if snapshot is None:
        return
    if _snapshot_still_matches(lock_path, snapshot):
        _safe_unlink(lock_path)


def create_temp_index(
    active_index: Path,
) -> Tuple[Optional[Path], Optional[str]]:
    """Reserve a temporary index pathname beside the active index.

    ``mkstemp`` is used only to obtain a unique name.  The zero-byte
    file is closed and unlinked before return so later ``read-tree``
    calls see an absent path rather than a malformed empty index.
    """
    try:
        fd, name = tempfile.mkstemp(
            prefix=f"{active_index.name}.git-fence-",
            dir=str(active_index.parent),
        )
    except OSError as exc:
        return None, f"Failed to create temporary index: {exc}"
    try:
        os.close(fd)
    except OSError:
        pass
    path = Path(name)
    try:
        path.unlink()
    except OSError as exc:
        return None, f"Failed to prepare temporary index path: {exc}"
    return path, None


def _acquire_git_index_lock_from(
    source_index: Path,
    git_lock: Path,
) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """Hard-link a complete journaled index at Git's lock path."""
    try:
        os.link(source_index, git_lock)
        lock_stat = git_lock.lstat()
        if not stat.S_ISREG(lock_stat.st_mode):
            return None, "Git index lock is not a regular file"
        after_git_lock_link(git_lock=git_lock, source_index=source_index)
        return (lock_stat.st_dev, lock_stat.st_ino), None
    except FileExistsError:
        return None, f"Git index is busy: {git_lock} already exists"
    except OSError as exc:
        return None, f"Failed to acquire Git index lock safely: {exc}"


def _unlink_git_lock_if_linked(git_lock: Path, source_index: Path) -> None:
    """Remove *git_lock* only when it is the same inode as a known index."""
    try:
        lock_stat = git_lock.lstat()
        source_stat = source_index.lstat()
        if (
            stat.S_ISREG(lock_stat.st_mode)
            and stat.S_ISREG(source_stat.st_mode)
            and (lock_stat.st_dev, lock_stat.st_ino)
            == (source_stat.st_dev, source_stat.st_ino)
        ):
            git_lock.unlink()
    except OSError:
        pass


def after_git_lock_link(*, git_lock: Path, source_index: Path) -> None:
    """Hook after an atomic hard-link claim, before ownership is returned."""
    del git_lock, source_index
    return None


def _recover_owned_git_lock(
    active_index: Path,
    git_lock: Path,
    journal: TransactionJournal,
) -> Optional[str]:
    """Remove only a Git lock whose content proves Git Fence ownership."""
    if not git_lock.exists():
        return None
    try:
        lock_stat = git_lock.lstat()
        if not stat.S_ISREG(lock_stat.st_mode):
            return "Git index lock is not a regular file; preserving it"
        reconcile_index, reconcile_err = _validated_temp_index(
            active_index, journal["reconcile_index"], label="reconciliation"
        )
        if reconcile_err or reconcile_index is None:
            return "Git index lock ownership cannot be proven; preserving it"
        reconcile_stat = reconcile_index.lstat()
        if (lock_stat.st_dev, lock_stat.st_ino) != (
            reconcile_stat.st_dev,
            reconcile_stat.st_ino,
        ):
            return "Git index lock is not provably Git Fence-owned; preserving it"
        identity = (lock_stat.st_dev, lock_stat.st_ino)
        current = git_lock.lstat()
        if (current.st_dev, current.st_ino) != identity:
            return "Git index lock changed during recovery; preserving it"
        git_lock.unlink()
        return None
    except OSError as exc:
        return f"Failed to recover Git Fence-owned Git index lock: {exc}"


def cleanup_temp_index(temp_index: Path) -> None:
    """Remove a temporary index and its possible ``.lock`` sibling."""
    _safe_unlink(temp_index)
    _safe_unlink(Path(str(temp_index) + ".lock"))


def cleanup_temp_index_checked(temp_index: Path) -> Optional[str]:
    """Remove a disposable index and report any artifact that remains."""
    errors: List[str] = []
    for path in (temp_index, Path(str(temp_index) + ".lock")):
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    if errors:
        return "Failed to clean preview index: " + "; ".join(errors)
    return None


def initialize_temp_index(
    repo_root: Path,
    env: Mapping[str, str],
) -> Optional[str]:
    """Populate the isolated index from ``HEAD``, or empty if unborn."""
    code, _out, _err = run_git(["rev-parse", "--verify", "HEAD"], repo_root)
    if code == 0:
        args = ["read-tree", "HEAD"]
    else:
        args = ["read-tree", "--empty"]
    code, _out, err = run_git(args, repo_root, env=env)
    if code != 0:
        detail = (err or "").strip() or "read-tree failed"
        return f"Failed to initialize temporary index: {detail}"
    return None


def prepare_isolated_tree(
    operation: str,
    *,
    repo_root: Path,
    env: Mapping[str, str],
    paths: List[str],
    files: List[str],
    diff_path: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Prepare and snapshot the exact tree used by preview and execution."""
    if operation not in {"commit", "patch"}:
        return None, f"Unsupported transaction operation: {operation}"

    init_err = initialize_temp_index(repo_root, env)
    if init_err:
        return None, init_err
    specs = [literal_pathspec(path) for path in paths]

    if operation == "commit":
        code, out, err = run_git(
            ["add", "-A", "--", *specs],
            repo_root,
            env=env,
        )
        if code != 0:
            detail = (err or out or "staging failed").strip()
            return None, f"Error staging files: {detail}"
    else:
        if diff_path is None:
            return None, "Patch input is unavailable"
        code, out, err = run_git(
            ["apply", "--cached", "--", str(diff_path)],
            repo_root,
            env=env,
        )
        if code != 0:
            detail = (err or out or "patch does not apply").strip()
            return None, f"Error: Failed to apply patch to index: {detail}"
        code, staged_out, staged_err = run_git(
            ["diff", "--cached", "--name-only", "-z"],
            repo_root,
            env=env,
        )
        if code != 0:
            return None, (
                "Failed to inspect staged patch paths: "
                f"{(staged_err or staged_out).strip()}"
            )
        staged_paths = _nul_paths(staged_out)
        if not staged_paths:
            return None, "No staged changes detected from patch input"
        unexpected = sorted(staged_paths.difference(paths))
        if unexpected:
            return None, (
                "Error: Patch staged unexpected file: "
                f"{unexpected[0]}\nAllowed files: {' '.join(files)}"
            )

    code, tree, tree_err = run_git(["write-tree"], repo_root, env=env)
    if code != 0:
        return None, (
            f"Failed to snapshot prepared {operation} tree: "
            f"{(tree_err or tree).strip()}"
        )
    prepared_tree = tree.strip()
    if operation == "commit":
        starting_head = _head_oid(repo_root)
        if starting_head:
            code, starting_tree, _tree_err = run_git(
                ["rev-parse", f"{starting_head}^{{tree}}"], repo_root
            )
            if code == 0 and starting_tree.strip() == prepared_tree:
                return None, f"No staged changes detected for: {' '.join(files)}"
    return prepared_tree, None


def canonicalize_repo_path(
    raw: str,
    *,
    cwd: Path,
    repo_root: Path,
) -> Tuple[Optional[str], Optional[str]]:
    """Return a repo-relative POSIX path for *raw*, or an error string."""
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = cwd / candidate
    # Resolve parents so ``.`` / ``..`` collapse, but do not follow a
    # final symlink: the index must record the link path, not its target.
    resolved = candidate.parent.resolve() / candidate.name
    root_resolved = repo_root.resolve()
    try:
        relative = resolved.relative_to(root_resolved)
    except ValueError:
        return None, f"Path is outside the repository: {raw}"
    posix = relative.as_posix()
    if posix in (".", ""):
        return None, f'"{raw}" is a directory; list specific files instead'
    return posix, None


def canonicalize_repo_paths(
    files: List[str],
    *,
    cwd: Path,
    repo_root: Path,
) -> Tuple[Optional[List[str]], Optional[str]]:
    """Canonicalize every path in *files* to repo-relative POSIX form."""
    resolved: List[str] = []
    for raw in files:
        path, err = canonicalize_repo_path(raw, cwd=cwd, repo_root=repo_root)
        if err or path is None:
            return None, err or f"Failed to resolve path: {raw}"
        resolved.append(path)
    return resolved, None


def before_full_file_commit(*, repo_root: Path, active_index: Path) -> None:
    """Hook after the transaction lock is held, before native ``git commit --only``.

    Production is a no-op.  Tests monkeypatch this to advance ``HEAD``
    with an unrequested path and assert that content is retained.
    """
    del repo_root, active_index
    return None


def before_patch_commit(*, repo_root: Path, active_index: Path) -> None:
    """Hook after patch preparation, before the active-state recheck."""
    del repo_root, active_index
    return None


def before_index_replace(*, repo_root: Path, commit_oid: str) -> None:
    """Hook after ref publication, before active-index replacement."""
    del repo_root, commit_oid
    return None


def before_ref_update(*, repo_root: Path, target_ref: str, expected_oid: str) -> None:
    """Hook immediately before the exact-ref compare-and-swap."""
    del repo_root, target_ref, expected_oid
    return None


def after_ref_update(*, repo_root: Path, commit_oid: str) -> None:
    """Hook after compare-and-swap succeeds, before in-memory publication state."""
    del repo_root, commit_oid
    return None


def before_recovery_index_replace(*, repo_root: Path, commit_oid: str) -> None:
    """Hook immediately before recovery's final state recheck and replace."""
    del repo_root, commit_oid
    return None


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


def _rolled_back(message: str) -> TransactionResult:
    return TransactionResult(
        outcome=TransactionOutcome.ROLLED_BACK,
        exit_code=1,
        message=message,
    )


def _recovery_required(message: str) -> TransactionResult:
    return TransactionResult(
        outcome=TransactionOutcome.RECOVERY_REQUIRED,
        exit_code=2,
        message=message,
    )


def _is_nothing_to_commit(stdout: str, stderr: str) -> bool:
    text = f"{stdout}\n{stderr}".lower()
    return "nothing to commit" in text or "no changes added" in text


def _head_oid(repo_root: Path) -> str:
    code, out, _err = run_git(["rev-parse", "--verify", "HEAD"], repo_root)
    return out.strip() if code == 0 else ""


def _head_ref(repo_root: Path) -> str:
    code, out, _err = run_git(["symbolic-ref", "-q", "HEAD"], repo_root)
    return out.strip() if code == 0 else ""


def _null_oid(repo_root: Path) -> str:
    code, out, _err = run_git(["rev-parse", "--show-object-format"], repo_root)
    return "0" * 64 if code == 0 and out.strip() == "sha256" else "0" * 40


def _snapshot_head(repo_root: Path) -> Tuple[Optional[Tuple[str, str]], Optional[str]]:
    """Capture a stable ``(object id, symbolic ref)`` pair."""
    for _attempt in range(3):
        ref_before = _head_ref(repo_root)
        oid = _head_oid(repo_root)
        ref_after = _head_ref(repo_root)
        if ref_before == ref_after:
            return (oid, ref_before), None
    return None, "HEAD changed branches while Git Fence captured transaction state"


def _unfinished_git_operation(repo_root: Path) -> Optional[str]:
    """Return an active Git operation name that Git Fence must not bypass."""
    operation_paths = {
        "merge": "MERGE_HEAD",
        "cherry-pick": "CHERRY_PICK_HEAD",
        "revert": "REVERT_HEAD",
        "rebase": "rebase-merge",
        "rebase (apply backend)": "rebase-apply",
        "sequencer": "sequencer",
    }
    for operation, git_path in operation_paths.items():
        code, out, _err = run_git(
            ["rev-parse", "--path-format=absolute", "--git-path", git_path],
            repo_root,
        )
        if code == 0 and Path(out.strip()).exists():
            return operation
    return None


def _staged_binary_diff_excluding(
    repo_root: Path,
    paths: List[str],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    exclusions = [f":(exclude,literal){path}" for path in paths]
    code, out, err = run_git(
        ["diff", "--cached", "--binary", "--", ".", *exclusions],
        repo_root,
        env=env,
    )
    if code != 0:
        return None, (err or out or "failed to inspect staged changes").strip()
    return out, None


def _working_tree_fingerprint_excluding(
    repo_root: Path,
    paths: List[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Fingerprint unrelated tracked working-tree content."""
    exclusions = [f":(exclude,literal){path}" for path in paths]
    code, listed, err = run_git(
        ["ls-files", "--cached", "-z", "--", ".", *exclusions],
        repo_root,
    )
    if code != 0:
        return None, (err or listed or "failed to inspect working tree").strip()
    excluded = set(paths)
    digest = hashlib.sha256()
    for raw in sorted(path for path in listed.split("\0") if path):
        if raw in excluded:
            continue
        digest.update(raw.encode("utf-8", errors="surrogateescape"))
        candidate = repo_root / raw
        try:
            info = candidate.lstat()
            digest.update(str(stat.S_IFMT(info.st_mode)).encode("ascii"))
            if stat.S_ISLNK(info.st_mode):
                digest.update(os.readlink(candidate).encode("utf-8"))
            elif stat.S_ISREG(info.st_mode):
                with candidate.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(65536), b""):
                        digest.update(chunk)
        except FileNotFoundError:
            digest.update(b"missing")
        except OSError as exc:
            return None, f"Failed to fingerprint working-tree path {raw}: {exc}"
    return digest.hexdigest(), None


def _preparation_state_error(
    repo_root: Path,
    active_index: Path,
    *,
    starting_head: str,
    starting_ref: str,
    starting_fingerprint: str,
    paths: List[str],
    unrelated_worktree_before: str,
) -> Optional[str]:
    if fingerprint_index(active_index) != starting_fingerprint:
        return (
            "The git index changed during the transaction; the external index "
            "state was preserved"
        )
    if _head_oid(repo_root) != starting_head:
        return "HEAD changed during the transaction; the external commit was preserved"
    if _head_ref(repo_root) != starting_ref:
        return "HEAD changed branches during the transaction"
    worktree_now, worktree_err = _working_tree_fingerprint_excluding(repo_root, paths)
    if worktree_err:
        return f"Failed to inspect unrelated working-tree content: {worktree_err}"
    if worktree_now != unrelated_worktree_before:
        return "Unrelated working-tree content changed before commit preparation"
    return None


def _nul_paths(value: str) -> Set[str]:
    return {path for path in value.split("\0") if path}


def _run_hook(
    hook_name: str,
    *,
    repo_root: Path,
    env: Mapping[str, str],
    args: Optional[List[str]] = None,
) -> Tuple[bool, str]:
    command = ["hook", "run", "--ignore-missing", hook_name]
    if args:
        command.extend(["--", *args])
    code, out, err = run_git(command, repo_root, env=env)
    return code == 0, (err or out).strip()


def _create_commit_object(
    message: str,
    *,
    repo_root: Path,
    env: Mapping[str, str],
    starting_head: str,
    prepared_tree: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Run commit hooks and create an unreferenced commit object."""
    ok, detail = _run_hook("pre-commit", repo_root=repo_root, env=env)
    if not ok:
        return None, "Commit failed: pre-commit hook failed"

    code, after_hook_tree, tree_err = run_git(["write-tree"], repo_root, env=env)
    if code != 0:
        return None, (
            "Commit failed: could not inspect the post-hook tree: "
            f"{(tree_err or after_hook_tree).strip()}"
        )
    if after_hook_tree.strip() != prepared_tree:
        return None, "Commit failed: pre-commit hook changed the prepared index"

    temp_dir = Path.home() / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    message_file: Optional[Path] = None
    try:
        fd, raw_path = tempfile.mkstemp(
            prefix="git-fence-message-",
            suffix=".txt",
            dir=str(temp_dir),
            text=True,
        )
        message_file = Path(raw_path)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(message)
            if not message.endswith("\n"):
                handle.write("\n")

        ok, detail = _run_hook(
            "prepare-commit-msg",
            repo_root=repo_root,
            env=env,
            args=[str(message_file), "message"],
        )
        if not ok:
            return None, "Commit failed: prepare-commit-msg hook failed"
        ok, detail = _run_hook(
            "commit-msg",
            repo_root=repo_root,
            env=env,
            args=[str(message_file)],
        )
        if not ok:
            return None, "Commit failed: commit-msg hook failed"

        args = ["commit-tree", prepared_tree]
        if starting_head:
            args.extend(["-p", starting_head])
        code, sign_out, _sign_err = run_git(
            ["config", "--bool", "commit.gpgsign"], repo_root
        )
        if code == 0 and sign_out.strip().lower() == "true":
            args.append("-S")
        args.extend(["-F", str(message_file)])
        code, out, err = run_git(args, repo_root, env=env)
        if code != 0:
            return None, f"Commit failed: {(err or out).strip()}"
        oid = out.strip()
        if not oid:
            return None, "Commit failed: commit-tree returned an empty object id"
        return oid, None
    finally:
        if message_file is not None:
            _safe_unlink(message_file)


def _publish_commit(
    commit_oid: str,
    *,
    repo_root: Path,
    active_index: Path,
    starting_head: str,
    starting_ref: str,
    starting_fingerprint: str,
    paths: List[str],
    unrelated_before: str,
    unrelated_worktree_before: str,
    journal_path: Path,
    journal: TransactionJournal,
) -> Tuple[Optional[TransactionResult], Optional[Path]]:
    """Atomically compare-and-swap ``HEAD`` and reconcile the active index."""
    git_lock = active_index.with_name(active_index.name + ".lock")
    reconcile_index: Optional[Path] = None
    owns_git_lock = False
    git_lock_identity: Optional[Tuple[int, int]] = None
    published = False
    try:
        if fingerprint_index(active_index) != starting_fingerprint:
            return (
                _rolled_back(
                    "The git index changed during the transaction; no commit was "
                    "published and the external index state was preserved"
                ),
                None,
            )
        if _head_oid(repo_root) != starting_head:
            return (
                _rolled_back(
                    "HEAD changed during the transaction; no commit was published "
                    "and the external commit was preserved"
                ),
                None,
            )
        if _head_ref(repo_root) != starting_ref:
            return (
                _rolled_back(
                    "HEAD changed branches during the transaction; no commit "
                    "was published"
                ),
                None,
            )
        working_tree_now, working_tree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if working_tree_err or working_tree_now != unrelated_worktree_before:
            return (
                _rolled_back(
                    "Unrelated working-tree content changed during the transaction; "
                    "no commit was published"
                ),
                None,
            )

        reconcile_index, err = create_temp_index(active_index)
        if err or reconcile_index is None:
            return _rolled_back(err or "Failed to create reconciliation index"), None
        journal_err = _update_transaction_journal(
            journal_path,
            journal,
            phase="reconciling",
            commit_oid=commit_oid,
            reconcile_index=reconcile_index,
        )
        if journal_err:
            return _rolled_back(journal_err), None
        reconcile_env = isolated_git_env(reconcile_index)
        if active_index.is_file():
            shutil.copyfile(active_index, reconcile_index)
        else:
            init_err = initialize_temp_index(repo_root, reconcile_env)
            if init_err:
                return _rolled_back(init_err), None

        specs = [literal_pathspec(path) for path in paths]
        code, out, err = run_git(
            ["reset", "-q", commit_oid, "--", *specs],
            repo_root,
            env=reconcile_env,
        )
        if code != 0:
            return (
                _rolled_back(
                    "Failed to prepare active-index reconciliation: "
                    f"{(err or out).strip()}"
                ),
                None,
            )
        unrelated_after, diff_err = _staged_binary_diff_excluding(
            repo_root, paths, env=reconcile_env
        )
        if diff_err or unrelated_after != unrelated_before:
            return (
                _rolled_back(
                    "Reconciliation would change unrelated staged content; no "
                    "commit was published"
                ),
                None,
            )
        reconcile_fingerprint = fingerprint_index(reconcile_index)
        if reconcile_fingerprint == MISSING_INDEX_FINGERPRINT:
            return (
                _rolled_back("Reconciliation index disappeared before publication"),
                None,
            )
        journal_err = _update_transaction_journal(
            journal_path,
            journal,
            phase="reconciling",
            commit_oid=commit_oid,
            reconcile_index=reconcile_index,
            reconcile_fingerprint=reconcile_fingerprint,
        )
        if journal_err:
            return _rolled_back(journal_err), None

        git_lock_identity, git_lock_err = _acquire_git_index_lock_from(
            reconcile_index, git_lock
        )
        if git_lock_err or git_lock_identity is None:
            return (
                _rolled_back(git_lock_err or "Failed to acquire Git index lock"),
                None,
            )
        owns_git_lock = True

        try:
            current_lock = git_lock.lstat()
        except OSError:
            current_lock = None
        if (
            current_lock is None
            or (
                current_lock.st_dev,
                current_lock.st_ino,
            )
            != git_lock_identity
        ):
            owns_git_lock = False
            return _rolled_back("Git index lock changed before publication"), None
        if fingerprint_index(active_index) != starting_fingerprint:
            return (
                _rolled_back(
                    "The git index changed before publication; the external index "
                    "state was preserved"
                ),
                None,
            )
        if _head_ref(repo_root) != starting_ref:
            return _rolled_back("HEAD changed branches before publication"), None
        working_tree_now, working_tree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if working_tree_err or working_tree_now != unrelated_worktree_before:
            return (
                _rolled_back(
                    "Unrelated working-tree content changed before publication"
                ),
                None,
            )

        expected = starting_head or _null_oid(repo_root)
        target_ref = starting_ref or "HEAD"
        before_ref_update(
            repo_root=repo_root,
            target_ref=target_ref,
            expected_oid=expected,
        )
        code, out, err = run_git(
            [
                "update-ref",
                "-m",
                "git-fence transaction",
                target_ref,
                commit_oid,
                expected,
            ],
            repo_root,
        )
        if code != 0:
            return (
                _rolled_back(
                    "HEAD changed before publication; no commit was published: "
                    f"{(err or out).strip()}"
                ),
                None,
            )
        after_ref_update(repo_root=repo_root, commit_oid=commit_oid)
        published = True
        head_journal_err = _update_transaction_journal(
            journal_path,
            journal,
            phase="head_advanced",
            commit_oid=commit_oid,
            reconcile_index=reconcile_index,
        )

        before_index_replace(repo_root=repo_root, commit_oid=commit_oid)
        try:
            current_lock = git_lock.lstat()
        except OSError:
            current_lock = None
        if (
            current_lock is None
            or (current_lock.st_dev, current_lock.st_ino) != git_lock_identity
            or fingerprint_index(active_index) != starting_fingerprint
        ):
            return (
                _recovery_required(
                    "Commit was published, but the active index or its lock "
                    f"changed before reconciliation. Recovery index: {reconcile_index}"
                ),
                reconcile_index,
            )
        if fingerprint_index(git_lock) != reconcile_fingerprint:
            return (
                _recovery_required(
                    "Commit was published, but the reconciliation index changed"
                ),
                reconcile_index,
            )
        if not _unrelated_staging_matches(
            repo_root,
            journal,
            env=isolated_git_env(git_lock),
        ):
            return (
                _recovery_required(
                    "Commit was published, but reconciliation changed unrelated "
                    "staged content"
                ),
                reconcile_index,
            )
        try:
            os.replace(git_lock, active_index)
            owns_git_lock = False
        except OSError as exc:
            return (
                _recovery_required(
                    "Commit was published, but the active index could not be "
                    f"reconciled: {exc}. Recovery index: {reconcile_index}"
                ),
                reconcile_index,
            )
        cleanup_temp_index(reconcile_index)
        reconcile_index = None

        working_tree_now, working_tree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if working_tree_err or working_tree_now != unrelated_worktree_before:
            return (
                _recovery_required(
                    "Commit was published, but unrelated working-tree content "
                    "changed before reconciliation completed"
                ),
                None,
            )

        verifying_journal_err = _update_transaction_journal(
            journal_path,
            journal,
            phase="verifying",
            commit_oid=commit_oid,
        )
        if head_journal_err or verifying_journal_err:
            return (
                _recovery_required(
                    head_journal_err
                    or verifying_journal_err
                    or "Failed to finalize transaction journal"
                ),
                None,
            )

        _run_hook("post-commit", repo_root=repo_root, env={})
        if _head_ref(repo_root) != starting_ref or _head_oid(repo_root) != commit_oid:
            return (
                _recovery_required(
                    "HEAD changed after Git Fence published the commit; the active "
                    f"index reflects {commit_oid}"
                ),
                None,
            )
        committed_journal_err = _update_transaction_journal(
            journal_path,
            journal,
            phase="committed",
            commit_oid=commit_oid,
        )
        if committed_journal_err:
            return _recovery_required(committed_journal_err), None

        return None, None
    except Exception as exc:
        ref_was_published = bool(
            published
            or (
                _head_ref(repo_root) == starting_ref
                and _head_oid(repo_root) == commit_oid
            )
        )
        if ref_was_published:
            return (
                _recovery_required(
                    "Commit was published before an unexpected failure: "
                    f"{exc}. Recovery index: {reconcile_index}"
                ),
                reconcile_index,
            )
        return _rolled_back(f"Commit publication failed: {exc}"), None
    finally:
        ref_is_published = bool(
            published
            or (
                _head_ref(repo_root) == starting_ref
                and _head_oid(repo_root) == commit_oid
            )
        )
        if reconcile_index is not None:
            _unlink_git_lock_if_linked(git_lock, reconcile_index)
        if reconcile_index is not None and not ref_is_published:
            cleanup_temp_index(reconcile_index)
        if owns_git_lock and git_lock_identity is not None:
            try:
                lock_stat = git_lock.lstat()
                if (lock_stat.st_dev, lock_stat.st_ino) == git_lock_identity:
                    git_lock.unlink()
            except OSError:
                pass


@signal_aware_transaction
def commit_patch(
    message: str,
    files: List[str],
    diff_path: Path,
    *,
    repo_root: Path,
    cwd: Path,
    force_lock: bool = False,
    expected_tree: Optional[str] = None,
) -> TransactionResult:
    """Commit patch hunks through an isolated index.

    Existing staged changes on intended paths are rejected before mutation.
    This makes reconciliation unambiguous and preserves every unrelated staged
    path in the active index while normal Git hooks operate on the patch index.
    """
    lock_path: Optional[Path] = None
    temp_index: Optional[Path] = None
    journal_path: Optional[Path] = None
    journal: Optional[TransactionJournal] = None
    owns_journal = False
    keep_journal = False
    try:
        active_index, err = resolve_active_index(repo_root)
        if err or active_index is None:
            return _rolled_back(err or "Failed to resolve git index")
        lock_path, err = acquire_transaction_lock(
            repo_root=repo_root,
            active_index=active_index,
            force=force_lock,
        )
        if err or lock_path is None:
            return _rolled_back(err or "Failed to acquire Git Fence index lock")

        paths, path_err = canonicalize_repo_paths(files, cwd=cwd, repo_root=repo_root)
        if path_err or paths is None:
            return _rolled_back(path_err or "Failed to resolve paths")
        specs = [literal_pathspec(path) for path in paths]

        unfinished = _unfinished_git_operation(repo_root)
        if unfinished is not None:
            return _rolled_back(
                f"Cannot create a Git Fence commit during an unfinished Git {unfinished}"
            )

        code, _out, overlap_err = run_git(
            ["diff", "--cached", "--quiet", "--", *specs],
            repo_root,
        )
        if code == 1:
            return _rolled_back(
                "Patch paths already contain staged changes; commit or unstage "
                "those paths before applying a patch"
            )
        if code != 0:
            return _rolled_back(
                "Failed to inspect staged patch overlap: " f"{overlap_err.strip()}"
            )

        head_snapshot, head_err = _snapshot_head(repo_root)
        if head_err or head_snapshot is None:
            return _recovery_required(head_err or "Failed to capture HEAD")
        starting_head, starting_ref = head_snapshot
        starting_fingerprint = fingerprint_index(active_index)
        unrelated_before, diff_err = _staged_binary_diff_excluding(repo_root, paths)
        if diff_err or unrelated_before is None:
            return _rolled_back(
                f"Failed to snapshot unrelated staging: {diff_err or 'unknown error'}"
            )
        unrelated_worktree_before, worktree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if worktree_err or unrelated_worktree_before is None:
            return _rolled_back(
                "Failed to snapshot unrelated working tree: "
                f"{worktree_err or 'unknown error'}"
            )

        journal_path = transaction_journal_path(active_index)
        if journal_path.exists():
            return _recovery_required(
                f"Existing transaction recovery journal requires attention: {journal_path}"
            )
        journal = TransactionJournal(
            schema_version=TRANSACTION_JOURNAL_SCHEMA_VERSION,
            transaction_id=str(uuid.uuid4()),
            phase="preparing",
            repository_root=str(repo_root),
            active_index=str(active_index),
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            unrelated_staged_fingerprint=_fingerprint_text(unrelated_before),
            intended_paths=paths,
            commit_oid="",
            prepared_index="",
            reconcile_index="",
            reconcile_fingerprint="",
        )
        journal_err = _write_transaction_journal(journal_path, journal)
        if journal_err:
            return _rolled_back(journal_err)
        owns_journal = True

        temp_index, err = create_temp_index(active_index)
        if err or temp_index is None:
            return _rolled_back(err or "Failed to create temporary index")
        journal_err = _update_transaction_journal(
            journal_path, journal, phase="preparing", prepared_index=temp_index
        )
        if journal_err:
            return _rolled_back(journal_err)
        env = isolated_git_env(temp_index)
        prepared_tree, prepare_err = prepare_isolated_tree(
            "patch",
            repo_root=repo_root,
            env=env,
            paths=paths,
            files=files,
            diff_path=diff_path,
        )
        if prepare_err or prepared_tree is None:
            return _rolled_back(prepare_err or "Failed to prepare patch tree")
        if expected_tree is not None and prepared_tree != expected_tree.lower():
            return _rolled_back(
                "Prepared tree does not match --expect-tree; repository or patch "
                "content changed after preview"
            )

        before_patch_commit(repo_root=repo_root, active_index=active_index)
        preparation_err = _preparation_state_error(
            repo_root,
            active_index,
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            paths=paths,
            unrelated_worktree_before=unrelated_worktree_before,
        )
        if preparation_err:
            return _rolled_back(preparation_err)
        commit_oid, commit_err = _create_commit_object(
            message,
            repo_root=repo_root,
            env=env,
            starting_head=starting_head,
            prepared_tree=prepared_tree,
        )
        if commit_err or commit_oid is None:
            hook_state_err = _preparation_state_error(
                repo_root,
                active_index,
                starting_head=starting_head,
                starting_ref=starting_ref,
                starting_fingerprint=starting_fingerprint,
                paths=paths,
                unrelated_worktree_before=unrelated_worktree_before,
            )
            if hook_state_err:
                keep_journal = True
                return _recovery_required(
                    f"Commit hook failed and changed external state: {hook_state_err}"
                )
            return _rolled_back(commit_err or "Commit failed")
        hook_worktree, hook_worktree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if hook_worktree_err or hook_worktree is None:
            keep_journal = True
            return _recovery_required(
                "Commit hook working-tree effects could not be inspected"
            )
        hook_state_err = _preparation_state_error(
            repo_root,
            active_index,
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            paths=paths,
            unrelated_worktree_before=hook_worktree,
        )
        if hook_state_err:
            keep_journal = True
            return _recovery_required(
                f"Commit hook changed external state: {hook_state_err}"
            )

        publish_result, _recovery_index = _publish_commit(
            commit_oid,
            repo_root=repo_root,
            active_index=active_index,
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            paths=paths,
            unrelated_before=unrelated_before,
            unrelated_worktree_before=hook_worktree,
            journal_path=journal_path,
            journal=journal,
        )
        if publish_result is not None:
            if publish_result.outcome is TransactionOutcome.RECOVERY_REQUIRED:
                keep_journal = True
            return publish_result

        return TransactionResult(
            outcome=TransactionOutcome.COMMITTED,
            exit_code=0,
            message=f'Committed "{message}" with {len(files)} file(s)',
            tree_oid=prepared_tree,
        )
    except TransactionInterrupted as exc:
        if journal is not None and journal["commit_oid"]:
            if _head_oid(repo_root) == journal["commit_oid"]:
                keep_journal = True
                return _recovery_required(
                    f"{exc}; commit publication requires confirmed recovery"
                )
        return _rolled_back(f"Patch commit failed: {exc}")
    except Exception as exc:
        return _rolled_back(f"Patch commit failed: {exc}")
    finally:
        if temp_index is not None:
            cleanup_temp_index(temp_index)
        published_head = bool(
            journal is not None
            and journal["phase"] != "committed"
            and journal["commit_oid"]
            and _head_oid(repo_root) == journal["commit_oid"]
        )
        if (
            owns_journal
            and journal_path is not None
            and not keep_journal
            and not published_head
        ):
            _safe_unlink(journal_path)
        if lock_path is not None:
            release_transaction_lock(lock_path)


@signal_aware_transaction
def commit_full_files(
    message: str,
    files: List[str],
    *,
    repo_root: Path,
    cwd: Path,
    force_lock: bool = False,
    expected_tree: Optional[str] = None,
) -> TransactionResult:
    """Commit complete working-tree versions through an isolated index."""
    lock_path: Optional[Path] = None
    temp_index: Optional[Path] = None
    journal_path: Optional[Path] = None
    journal: Optional[TransactionJournal] = None
    owns_journal = False
    keep_journal = False
    try:
        active_index, err = resolve_active_index(repo_root)
        if err or active_index is None:
            return _rolled_back(err or "Failed to resolve git index")
        lock_path, err = acquire_transaction_lock(
            repo_root=repo_root,
            active_index=active_index,
            force=force_lock,
        )
        if err or lock_path is None:
            return _rolled_back(err or "Failed to acquire Git Fence index lock")
        paths, path_err = canonicalize_repo_paths(files, cwd=cwd, repo_root=repo_root)
        if path_err or paths is None:
            return _rolled_back(path_err or "Failed to resolve paths")
        specs = [literal_pathspec(path) for path in paths]

        unfinished = _unfinished_git_operation(repo_root)
        if unfinished is not None:
            return _rolled_back(
                f"Cannot create a Git Fence commit during an unfinished Git {unfinished}"
            )

        code, _out, staged_err = run_git(
            ["diff", "--cached", "--quiet", "--", *specs], repo_root
        )
        has_staged = code == 1
        if code not in (0, 1):
            return _rolled_back(
                "Failed to inspect staged changes: " f"{staged_err.strip()}"
            )
        code, _out, unstaged_err = run_git(["diff", "--quiet", "--", *specs], repo_root)
        has_unstaged = code == 1
        if code not in (0, 1):
            return _rolled_back(
                "Failed to inspect working-tree changes: " f"{unstaged_err.strip()}"
            )
        if has_staged and has_unstaged:
            return _rolled_back(
                "Commit paths contain both staged and unstaged changes; "
                "commit or unstage those paths before a whole-file commit"
            )

        head_snapshot, head_err = _snapshot_head(repo_root)
        if head_err or head_snapshot is None:
            return _recovery_required(head_err or "Failed to capture HEAD")
        starting_head, starting_ref = head_snapshot
        starting_fingerprint = fingerprint_index(active_index)
        unrelated_before, diff_err = _staged_binary_diff_excluding(repo_root, paths)
        if diff_err or unrelated_before is None:
            return _rolled_back(
                f"Failed to snapshot unrelated staging: {diff_err or 'unknown error'}"
            )
        unrelated_worktree_before, worktree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if worktree_err or unrelated_worktree_before is None:
            return _rolled_back(
                "Failed to snapshot unrelated working tree: "
                f"{worktree_err or 'unknown error'}"
            )

        journal_path = transaction_journal_path(active_index)
        if journal_path.exists():
            return _recovery_required(
                f"Existing transaction recovery journal requires attention: {journal_path}"
            )
        journal = TransactionJournal(
            schema_version=TRANSACTION_JOURNAL_SCHEMA_VERSION,
            transaction_id=str(uuid.uuid4()),
            phase="preparing",
            repository_root=str(repo_root),
            active_index=str(active_index),
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            unrelated_staged_fingerprint=_fingerprint_text(unrelated_before),
            intended_paths=paths,
            commit_oid="",
            prepared_index="",
            reconcile_index="",
            reconcile_fingerprint="",
        )
        journal_err = _write_transaction_journal(journal_path, journal)
        if journal_err:
            return _rolled_back(journal_err)
        owns_journal = True

        temp_index, err = create_temp_index(active_index)
        if err or temp_index is None:
            return _rolled_back(err or "Failed to create temporary index")
        journal_err = _update_transaction_journal(
            journal_path, journal, phase="preparing", prepared_index=temp_index
        )
        if journal_err:
            return _rolled_back(journal_err)
        env = isolated_git_env(temp_index)
        prepared_tree, prepare_err = prepare_isolated_tree(
            "commit",
            repo_root=repo_root,
            env=env,
            paths=paths,
            files=files,
        )
        if prepare_err or prepared_tree is None:
            return _rolled_back(prepare_err or "Failed to prepare commit tree")
        if expected_tree is not None and prepared_tree != expected_tree.lower():
            return _rolled_back(
                "Prepared tree does not match --expect-tree; repository content "
                "changed after preview"
            )

        before_full_file_commit(repo_root=repo_root, active_index=active_index)
        preparation_err = _preparation_state_error(
            repo_root,
            active_index,
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            paths=paths,
            unrelated_worktree_before=unrelated_worktree_before,
        )
        if preparation_err:
            return _rolled_back(preparation_err)
        commit_oid, commit_err = _create_commit_object(
            message,
            repo_root=repo_root,
            env=env,
            starting_head=starting_head,
            prepared_tree=prepared_tree,
        )
        if commit_err or commit_oid is None:
            hook_state_err = _preparation_state_error(
                repo_root,
                active_index,
                starting_head=starting_head,
                starting_ref=starting_ref,
                starting_fingerprint=starting_fingerprint,
                paths=paths,
                unrelated_worktree_before=unrelated_worktree_before,
            )
            if hook_state_err:
                keep_journal = True
                return _recovery_required(
                    f"Commit hook failed and changed external state: {hook_state_err}"
                )
            if commit_err and _is_nothing_to_commit("", commit_err):
                return _rolled_back(
                    f"No staged changes detected for: {' '.join(files)}"
                )
            return _rolled_back(commit_err or "Commit failed")
        hook_worktree, hook_worktree_err = _working_tree_fingerprint_excluding(
            repo_root, paths
        )
        if hook_worktree_err or hook_worktree is None:
            keep_journal = True
            return _recovery_required(
                "Commit hook working-tree effects could not be inspected"
            )
        hook_state_err = _preparation_state_error(
            repo_root,
            active_index,
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            paths=paths,
            unrelated_worktree_before=hook_worktree,
        )
        if hook_state_err:
            keep_journal = True
            return _recovery_required(
                f"Commit hook changed external state: {hook_state_err}"
            )

        publish_result, _recovery_index = _publish_commit(
            commit_oid,
            repo_root=repo_root,
            active_index=active_index,
            starting_head=starting_head,
            starting_ref=starting_ref,
            starting_fingerprint=starting_fingerprint,
            paths=paths,
            unrelated_before=unrelated_before,
            unrelated_worktree_before=hook_worktree,
            journal_path=journal_path,
            journal=journal,
        )
        if publish_result is not None:
            if publish_result.outcome is TransactionOutcome.RECOVERY_REQUIRED:
                keep_journal = True
            return publish_result

        return TransactionResult(
            outcome=TransactionOutcome.COMMITTED,
            exit_code=0,
            message=f'Committed "{message}" with {len(files)} file(s)',
            tree_oid=prepared_tree,
        )
    except TransactionInterrupted as exc:
        if journal is not None and journal["commit_oid"]:
            if _head_oid(repo_root) == journal["commit_oid"]:
                keep_journal = True
                return _recovery_required(
                    f"{exc}; commit publication requires confirmed recovery"
                )
        return _rolled_back(f"Commit failed: {exc}")
    except Exception as exc:
        return _rolled_back(f"Commit failed: {exc}")
    finally:
        if temp_index is not None:
            cleanup_temp_index(temp_index)
        published_head = bool(
            journal is not None
            and journal["phase"] != "committed"
            and journal["commit_oid"]
            and _head_oid(repo_root) == journal["commit_oid"]
        )
        if (
            owns_journal
            and journal_path is not None
            and not keep_journal
            and not published_head
        ):
            _safe_unlink(journal_path)
        if lock_path is not None:
            release_transaction_lock(lock_path)


def _validated_temp_index(
    active_index: Path,
    raw: str,
    *,
    label: str,
) -> Tuple[Optional[Path], Optional[str]]:
    if not raw:
        return None, f"Recovery journal does not name a {label} index"
    candidate = Path(raw)
    try:
        candidate_parent = candidate.parent.resolve()
        active_parent = active_index.parent.resolve()
    except OSError as exc:
        return None, f"Recovery index path cannot be resolved: {exc}"
    expected_prefix = f"{active_index.name}.git-fence-"
    if candidate_parent != active_parent or not candidate.name.startswith(
        expected_prefix
    ):
        return None, f"Recovery journal names an unsafe {label} index path"
    if not candidate.is_file():
        return None, f"Recovery {label} index is missing: {candidate}"
    return candidate, None


def _validated_reconcile_index(
    repo_root: Path,
    active_index: Path,
    journal: TransactionJournal,
) -> Tuple[Optional[Path], Optional[str]]:
    candidate, err = _validated_temp_index(
        active_index, journal["reconcile_index"], label="reconciliation"
    )
    if err or candidate is None:
        return candidate, err
    expected_fingerprint = journal["reconcile_fingerprint"]
    if not expected_fingerprint:
        return None, "Recovery journal lacks reconciliation-index integrity data"
    if fingerprint_index(candidate) != expected_fingerprint:
        return None, "Recovery reconciliation index failed its integrity check"
    unrelated, diff_err = _staged_binary_diff_excluding(
        repo_root,
        journal["intended_paths"],
        env=isolated_git_env(candidate),
    )
    if diff_err or unrelated is None:
        return None, "Recovery could not inspect unrelated staged content"
    if _fingerprint_text(unrelated) != journal["unrelated_staged_fingerprint"]:
        return None, "Recovery reconciliation index changed unrelated staged content"
    return candidate, None


def _unrelated_staging_matches(
    repo_root: Path,
    journal: TransactionJournal,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    unrelated, err = _staged_binary_diff_excluding(
        repo_root, journal["intended_paths"], env=env
    )
    return (
        err is None
        and unrelated is not None
        and _fingerprint_text(unrelated) == journal["unrelated_staged_fingerprint"]
    )


def _cleanup_prepared_recovery_index(
    active_index: Path,
    journal: TransactionJournal,
) -> Optional[str]:
    if not journal["prepared_index"]:
        return None
    prepared, err = _validated_temp_index(
        active_index, journal["prepared_index"], label="prepared"
    )
    if err and "is missing:" in err:
        return None
    if err or prepared is None:
        return err or "Recovery prepared index is unavailable"
    cleanup_temp_index(prepared)
    return None


def _remove_journal_durably(path: Path) -> Optional[str]:
    try:
        path.unlink()
        if os.name != "nt":
            directory_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    except OSError as exc:
        return f"Failed to remove transaction recovery journal: {exc}"
    return None


def recover_transaction(
    repo_root: Path,
    *,
    confirm: bool = False,
    action: Optional[str] = None,
    expected_state: Optional[str] = None,
    dry_run: bool = False,
) -> Tuple[int, str]:
    """Finish or clear one durable transaction journal without guessing."""
    active_index, index_err = resolve_active_index(repo_root)
    if index_err or active_index is None:
        return 1, index_err or "Failed to resolve git index"
    journal_path = transaction_journal_path(active_index)
    if not journal_path.exists() and not journal_path.is_symlink():
        return 0, "No transaction recovery journal is present"
    journal, journal_err = load_transaction_journal(journal_path)
    if journal_err or journal is None:
        return 2, journal_err or "Transaction recovery journal is invalid"
    if not _same_resolved_path(journal["repository_root"], repo_root):
        return 2, "Transaction recovery journal belongs to another repository"
    if not _same_resolved_path(journal["active_index"], active_index):
        return 2, "Transaction recovery journal belongs to another active index"
    if journal.get("operation") == "restore":
        if action is None:
            return 2, "Restore recovery requires an explicit finish or rollback preview and state token"
        from .restore import git_restore_recover
        code, report = git_restore_recover(action=action or "", expected_state=expected_state,
                                          confirm=confirm, dry_run=dry_run, cwd=repo_root)
        return code, report["message"]
    if action is not None or expected_state is not None or dry_run:
        return 1, "Recovery action, state, and preview flags apply only to restore journals"
    if not confirm:
        return 2, (
            f"Recovery confirmation required for transaction "
            f"{journal['transaction_id']} in phase {journal['phase']}"
        )

    lock_path, lock_err = acquire_transaction_lock(
        repo_root=repo_root,
        active_index=active_index,
        force=True,
    )
    if lock_err or lock_path is None:
        return 2, lock_err or "Failed to acquire Git Fence recovery lock"

    git_lock = active_index.with_name(active_index.name + ".lock")
    owns_git_lock = False
    git_lock_identity: Optional[Tuple[int, int]] = None
    recovery_index: Optional[Path] = None
    try:
        git_lock_recovery_err = _recover_owned_git_lock(active_index, git_lock, journal)
        if git_lock_recovery_err:
            return 2, git_lock_recovery_err
        current_head = _head_oid(repo_root)
        current_ref = _head_ref(repo_root)
        starting_head = journal["starting_head"]
        starting_ref = journal["starting_ref"]
        commit_oid = journal["commit_oid"]

        if current_ref != starting_ref:
            return 2, (
                "Recovery cannot proceed because HEAD no longer names the "
                "transaction's starting ref"
            )

        if current_head == starting_head:
            if journal["reconcile_index"]:
                recovery_index, recovery_err = _validated_temp_index(
                    active_index,
                    journal["reconcile_index"],
                    label="reconciliation",
                )
                if recovery_err and "is missing:" in recovery_err:
                    recovery_index = None
                    recovery_err = None
                if recovery_err:
                    return 2, recovery_err or "Recovery index is unavailable"
                if recovery_index is not None:
                    cleanup_temp_index(recovery_index)
            prepared_err = _cleanup_prepared_recovery_index(active_index, journal)
            if prepared_err:
                return 2, prepared_err
            remove_err = _remove_journal_durably(journal_path)
            if remove_err:
                return 2, remove_err
            return (
                0,
                "Rolled back incomplete transaction; HEAD and index were preserved",
            )

        if not commit_oid or current_head != commit_oid:
            return 2, (
                "Recovery cannot prove a safe state: HEAD matches neither the "
                "starting commit nor the Git Fence commit"
            )

        paths = journal["intended_paths"]
        specs = [literal_pathspec(path) for path in paths]
        code, _out, _err = run_git(
            ["diff", "--cached", "--quiet", commit_oid, "--", *specs], repo_root
        )
        intended_index_is_reconciled = code == 0
        if code not in (0, 1):
            return 2, "Recovery could not inspect intended active-index entries"

        if not intended_index_is_reconciled:
            recovery_index, recovery_err = _validated_reconcile_index(
                repo_root, active_index, journal
            )
            if recovery_err or recovery_index is None:
                return 2, recovery_err or "Recovery index is unavailable"
            if fingerprint_index(active_index) != journal["starting_fingerprint"]:
                return 2, (
                    "The active index changed after the interrupted transaction; "
                    f"preserving recovery index {recovery_index}"
                )
            git_lock_identity, git_lock_err = _acquire_git_index_lock_from(
                recovery_index, git_lock
            )
            if git_lock_err or git_lock_identity is None:
                return 2, git_lock_err or "Failed to acquire Git index lock"
            owns_git_lock = True
            try:
                current_lock = git_lock.lstat()
            except OSError:
                current_lock = None
            if (
                current_lock is None
                or (
                    current_lock.st_dev,
                    current_lock.st_ino,
                )
                != git_lock_identity
            ):
                owns_git_lock = False
                return 2, "Git index lock changed during recovery"
            if fingerprint_index(active_index) != journal["starting_fingerprint"]:
                return 2, "The active index changed while recovery held its lock"
            before_recovery_index_replace(repo_root=repo_root, commit_oid=commit_oid)
            if (
                _head_ref(repo_root) != starting_ref
                or _head_oid(repo_root) != commit_oid
            ):
                return 2, "HEAD changed before recovery could reconcile the index"
            recovery_index, recovery_err = _validated_reconcile_index(
                repo_root, active_index, journal
            )
            if recovery_err or recovery_index is None:
                return 2, recovery_err or "Recovery index is unavailable"
            if fingerprint_index(git_lock) != journal["reconcile_fingerprint"]:
                return 2, "Git index lock changed during recovery"
            if not _unrelated_staging_matches(
                repo_root,
                journal,
                env=isolated_git_env(git_lock),
            ):
                return 2, "Git index lock changed unrelated staged content"
            if (
                _head_ref(repo_root) != starting_ref
                or _head_oid(repo_root) != commit_oid
            ):
                return 2, "HEAD changed before recovery could replace the index"
            if fingerprint_index(active_index) != journal["starting_fingerprint"]:
                return 2, "The active index changed before recovery replacement"
            os.replace(git_lock, active_index)
            owns_git_lock = False

        code, _out, _err = run_git(
            ["diff", "--cached", "--quiet", commit_oid, "--", *specs], repo_root
        )
        if code != 0:
            return 2, "Recovery could not verify intended active-index entries"
        if not _unrelated_staging_matches(repo_root, journal):
            return 2, "Recovery could not verify unrelated staged content"
        if _head_ref(repo_root) != starting_ref or _head_oid(repo_root) != commit_oid:
            return 2, "HEAD changed before recovery could be finalized"
        prepared_err = _cleanup_prepared_recovery_index(active_index, journal)
        if prepared_err:
            return 2, prepared_err
        if journal["reconcile_index"]:
            recovery_index, recovery_err = _validated_reconcile_index(
                repo_root, active_index, journal
            )
            if recovery_err and "is missing:" not in recovery_err:
                return 2, recovery_err
            if recovery_index is not None:
                cleanup_temp_index(recovery_index)
        if _head_ref(repo_root) != starting_ref or _head_oid(repo_root) != commit_oid:
            return 2, "HEAD changed before recovery journal removal"
        remove_err = _remove_journal_durably(journal_path)
        if remove_err:
            return 2, remove_err
        return 0, f"Recovered committed transaction {commit_oid}"
    except OSError as exc:
        return 2, f"Transaction recovery failed: {exc}"
    finally:
        if recovery_index is not None:
            _unlink_git_lock_if_linked(git_lock, recovery_index)
        if owns_git_lock and git_lock_identity is not None:
            try:
                lock_stat = git_lock.lstat()
                if (lock_stat.st_dev, lock_stat.st_ino) == git_lock_identity:
                    git_lock.unlink()
            except OSError:
                pass
        release_transaction_lock(lock_path)
