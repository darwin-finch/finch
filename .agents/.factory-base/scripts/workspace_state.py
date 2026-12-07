#!/usr/bin/env python3
"""Validate, write and report clone-local workspace inventory; never clean up work."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = Path(__file__).parents[1] / "schemas" / "local-workspace-state.v1.schema.json"
FORMATS = FormatChecker()
if "date-time" not in FORMATS.checkers:
    @FORMATS.checks("date-time", raises=ValueError)
    def check_date_time(value):
        if not isinstance(value, str):
            return True
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True

VALIDATOR = Draft202012Validator(json.loads(SCHEMA.read_text()), format_checker=FORMATS)


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"}}
    return subprocess.check_output(["git", "-C", str(repo), *args], env=env, text=True, stderr=subprocess.PIPE)


def common_dir(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").rstrip("\n")).resolve()


def worktrees(repo: Path) -> list[dict]:
    result = []
    current = {}
    for field in git(repo, "worktree", "list", "--porcelain", "-z").split("\0"):
        if not field:
            if current:
                path = Path(current["worktree"])
                current["primary"] = not result
                current["present"] = path.is_dir() and "prunable" not in current
                if current["present"] and "bare" not in current:
                    try:
                        current["present"] = (common_dir(path) == common_dir(repo) and
                                              Path(git(path, "rev-parse", "--show-toplevel").rstrip("\n")).resolve() == path.resolve())
                    except subprocess.CalledProcessError:
                        current["present"] = False
                result.append(current)
                current = {}
            continue
        key, _, value = field.partition(" ")
        current[key] = value if value else True
    if not result:
        raise ValueError("Git reported no primary worktree")
    return result


def private_dir(path: Path, *, create: bool = True) -> None:
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"not a private directory: {path}")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError(f"directory permissions must exclude group/others: {path}")


def sync_dir(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_file(path: Path, data: bytes, *, create: bool = False) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        if create:
            os.link(name, path)  # Atomic create without replacing an existing file.
        else:
            os.replace(name, path)
        sync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def read_private(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"not a regular private file: {path}")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError(f"file permissions must exclude group/others: {path}")
    return path.read_bytes()


def machine_id(root: Path, *, create: bool = False) -> str:
    path = root / "machine-id"
    if create:
        private_dir(root)
        if not path.exists():
            try:
                atomic_file(path, (str(uuid.uuid4()) + "\n").encode(), create=True)
            except FileExistsError:
                pass  # Concurrent initializer won; read the winner's identity.
    value = read_private(path).decode().strip()
    if not value:
        raise ValueError("empty machine id")
    return value


def load(data: bytes) -> dict:
    def unique(pairs: list[tuple]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    record = json.loads(data, object_pairs_hook=unique)
    errors = list(VALIDATOR.iter_errors(record))
    if errors:
        raise ValueError("invalid record at " + (errors[0].json_path or "$"))
    return record


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_identity(record: dict, machine: str, primary: Path) -> Path:
    if record["machine_id"] != machine:
        raise ValueError("record machine_id differs from local machine-id")
    if Path(record["repository"]).resolve() != primary:
        raise ValueError("record repository differs from Git's primary worktree")
    path = Path(record["worktree"])
    if not path.is_absolute():
        raise ValueError("record worktree is not an absolute path on this machine")
    resolved = path.resolve()
    if resolved == primary:
        raise ValueError("primary worktree is protected and cannot be registered")
    return resolved


def process_start() -> str:
    # Record the OS-observed process start, not a synthetic liveness timestamp.
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
    value = subprocess.check_output(["ps", "-o", "lstart=", "-p", str(os.getpid())], env=env, text=True)
    return datetime.strptime(value.strip(), "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc).isoformat()


def write(repo: Path, root: Path, record: dict, expected: str | None, writer: str) -> dict:
    if not writer.strip():
        raise ValueError("writer identity cannot be empty")
    machine = machine_id(root, create=True)
    observed = worktrees(repo)
    primary = Path(observed[0]["worktree"]).resolve()
    workspace = validate_identity(record, machine, primary)
    directory = root / "workspaces"
    private_dir(directory)
    path = directory / (record["workspace_id"] + ".json")
    lock = path.with_suffix(".lock")
    metadata = {"machine_id": machine, "harness": record["harness"], "session": writer,
                "pid": os.getpid(), "started_at": process_start()}
    # A leftover lock is a recovery blocker. Never break it by age or PID alone.
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(metadata, stream)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists() or path.is_symlink():
            old = read_private(path)
            if expected is None or digest(old) != expected:
                raise ValueError("record already exists or expected digest differs")
            previous = load(old)
            if previous["workspace_id"] != record["workspace_id"] or previous["worktree"] != record["worktree"] or validate_identity(previous, machine, primary) != workspace:
                raise ValueError("record identity cannot be replaced")
        elif expected is not None:
            raise ValueError("expected record does not exist")
        matches = [w for w in observed if Path(w["worktree"]).resolve() == workspace and w["present"]]
        if not matches:
            if expected is None:
                raise ValueError("new record must refer to an observed Git worktree")
            if record["state"] not in ("recovery_needed", "cleanup_blocked", "retired"):
                raise ValueError("missing worktree permits only recovery, blocked cleanup or recorded retirement")
            # A reoccupied path is not the missing workspace. Do not inspect or
            # act on the unrelated occupant during an inventory-only transition.
        elif (common_dir(workspace) != common_dir(repo) or
              Path(git(workspace, "rev-parse", "--show-toplevel").rstrip("\n")).resolve() != workspace):
            raise ValueError("record worktree does not belong to this Git clone")
        data = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode()
        atomic_file(path, data, create=expected is None)
        return {"file": str(path), "digest": digest(data)}
    finally:
        lock.unlink()
        sync_dir(directory)


def report(repo: Path, root: Path) -> dict:
    observed = worktrees(repo)
    primary = Path(observed[0]["worktree"]).resolve()
    records, invalid, missing, duplicates, locks, orphaned = [], [], [], [], [], []
    by_path = defaultdict(list)
    directory = root / "workspaces"
    if root.exists() or root.is_symlink():
        private_dir(root, create=False)
    machine_file = root / "machine-id"
    machine = machine_id(root) if machine_file.exists() or machine_file.is_symlink() else None
    known = {Path(w["worktree"]).resolve(): w for w in observed}
    if directory.exists() or directory.is_symlink():
        private_dir(directory, create=False)
        for file in sorted(directory.glob("*.json")):
            try:
                data = read_private(file)
                record = load(data)
                if file.stem != record["workspace_id"]:
                    raise ValueError("filename does not match workspace_id")
                workspace = validate_identity(record, machine, primary)
                records.append({"file": str(file), "digest": digest(data), "record": record})
                by_path[workspace].append(record["workspace_id"])
                if workspace not in known or not known[workspace]["present"]:
                    missing.append(record["workspace_id"])
            except (OSError, ValueError) as error:
                invalid.append({"file": str(file), "error": str(error)})
        locks = [str(p) for p in sorted(directory.glob("*.lock"))]
    for path, ids in sorted(by_path.items()):
        if len(ids) > 1:
            duplicates.append({"worktree": str(path), "workspace_ids": ids})
    for path, w in known.items():
        if not w["primary"] and path not in by_path:
            orphaned.append(str(path))
    return {"machine_id": machine, "worktrees": observed, "records": records, "invalid_records": invalid,
            "missing_worktrees": missing, "duplicate_records": duplicates, "orphan_worktrees": orphaned, "locks": locks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="any worktree in the clone")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("machine-id")
    commands.add_parser("report")
    validate = commands.add_parser("validate")
    validate.add_argument("record", type=Path)
    writer = commands.add_parser("write")
    writer.add_argument("record", type=Path)
    writer.add_argument("--expected-digest", help="SHA-256 digest previously reported for the record")
    writer.add_argument("--writer", required=True, help="actual writing harness/session identity")
    args = parser.parse_args()
    try:
        if args.command == "validate":
            load(args.record.read_bytes())
            print("valid")
            return 0
        root = common_dir(args.repo) / "software-factory"
        if args.command == "machine-id":
            print(machine_id(root, create=True))
        elif args.command == "report":
            print(json.dumps(report(args.repo, root), indent=2))
        elif args.command == "write":
            print(json.dumps(write(args.repo, root, load(args.record.read_bytes()), args.expected_digest, args.writer)))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"workspace-state: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
