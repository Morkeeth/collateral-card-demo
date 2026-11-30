"""Saved progress for the Base Sepolia runners: one setup, one run at a time, no half-written files.

The file never holds a key or a signature. It is kept outside this repository, and only its owner
can read it. A file that is damaged or belongs to another setup stops the run and is left as it is.
"""
import fcntl
import json
import os
import secrets
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_DIR = Path.home() / ".local/state/stock-desk"


NEW, REUSED = "new in this run", "reused from an earlier run"


class ProgressError(Exception):
    """The saved progress cannot be used safely. Nothing was sent."""


@contextmanager
def _lock(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)  # the lock file stays; the system drops the lock on a crash
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProgressError("Another run is using this wallet or progress file. Stopping.") from None
        yield
    finally:
        os.close(fd)


def _write(path, data):
    """Write a whole new file beside the old one, then swap it in. mkstemp makes it owner-only."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(data, indent=2) + "\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def _read(path, setup):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ProgressError(f"{path} is damaged or cannot be read. Not starting again from nothing.") from None
    if (not isinstance(data, dict) or not isinstance(data.get("setup"), dict) or not data.get("run_id")
            or not isinstance(data.get("calls"), dict)):
        raise ProgressError(f"{path} is damaged, or was made before progress files named their setup. Not using it.")
    if data["setup"] != setup:
        raise ProgressError(f"{path} belongs to another chain, contract, wallet, seller or list of calls. Not using it.")
    return data


@contextmanager
def open_progress(path, setup, wallet_lock=None):
    """Yield (progress, save). `wallet_lock` also stops a second run that uses another file."""
    path = Path(path).resolve()
    if path.is_relative_to(ROOT):
        raise ProgressError("Keep the progress file outside the repository. Choose another --state path.")
    with _lock(wallet_lock or path.with_name(path.name + ".wallet.lock")), _lock(path.with_name(path.name + ".lock")):
        if path.exists():
            data = _read(path, setup)
        else:
            data = {"setup": setup, "run_id": secrets.token_hex(16), "calls": {}}
            _write(path, data)
        yield data, lambda: _write(path, data)


def run_mode(where, status):
    """What a receipt calls this run. Only a run that sent everything itself gets the plain name."""
    sent = sum(s == NEW for s in status.values())
    if sent == len(status):
        return where
    if sent:
        return f"resumed run on {where}: {sent} new transactions, {len(status) - sent} reused"
    return f"nothing sent: saved results of an earlier run on {where}"


def check_new_receipt(path):
    """Before anything is sent: the receipt must be a new file in a folder that exists."""
    if os.path.lexists(path) or not Path(path).parent.is_dir():
        raise SystemExit(f"{path} already exists or its folder does not. Choose a new --out path. Nothing was sent.")


def write_receipt(path, text):
    with open(path, "x", encoding="utf-8") as out:  # "x" never overwrites
        out.write(text)


def wallet_lock(folder, chain_id, wallet):
    return Path(folder) / f"wallet-{chain_id}-{wallet.lower()}.lock"
