"""Dipo Code v3.0: Non-invasive Git Shadow Checkpoints & 1-Click Rollback.

Creates lightweight snapshot commits using ``git stash create`` (falling back to ``HEAD``
when working tree is clean) and pins them under ``refs/dipo-checkpoints/<id>`` without
touching the user's branch history, staging area, or git stash list.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CHECKPOINT_REF_PREFIX = "refs/dipo-checkpoints/"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,80}$")


class CheckpointError(RuntimeError):
    """Raised when a Git checkpoint operation cannot be completed."""


@dataclass(frozen=True, slots=True)
class GitCheckpoint:
    """Metadata for one Git shadow checkpoint."""

    checkpoint_id: str
    ref: str
    commit_sha: str
    label: str
    created_at: str
    dirty: bool
    changed_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["changed_files"] = list(self.changed_files)
        return data


def _run_git(repo_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CheckpointError(f"Git command failed: {exc}") from exc


def _resolve_git_root(path: str | Path) -> Path:
    target = Path(path).resolve()
    if target.is_file():
        target = target.parent
    if not target.is_dir():
        raise CheckpointError(f"Directory does not exist: {path}")
    proc = _run_git(target, "rev-parse", "--show-toplevel")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise CheckpointError(f"Not inside a Git repository: {path}")
    return Path(proc.stdout.strip()).resolve()


def _metadata_file(git_root: Path) -> Path:
    return git_root / ".git" / "dipo-checkpoints.json"


def _load_metadata(git_root: Path) -> dict[str, dict[str, Any]]:
    meta_path = _metadata_file(git_root)
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_metadata(git_root: Path, data: dict[str, dict[str, Any]]) -> None:
    meta_path = _metadata_file(git_root)
    try:
        meta_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def create_checkpoint(
    repo_path: str | Path,
    *,
    label: str = "manual",
) -> GitCheckpoint:
    """Create a non-invasive Git shadow checkpoint of the current working tree."""
    git_root = _resolve_git_root(repo_path)

    status = _run_git(git_root, "status", "--porcelain")
    changed_files = tuple(
        line[3:].strip()
        for line in status.stdout.splitlines()
        if len(line) >= 4 and line[3:].strip()
    )

    stash_proc = _run_git(git_root, "stash", "create", f"dipo-checkpoint:{label}")
    commit_sha = stash_proc.stdout.strip()
    dirty = bool(commit_sha)
    if not commit_sha:
        head_proc = _run_git(git_root, "rev-parse", "HEAD")
        if head_proc.returncode != 0 or not head_proc.stdout.strip():
            raise CheckpointError(
                "Repository has no commits yet; make an initial commit first."
            )
        commit_sha = head_proc.stdout.strip()

    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    checkpoint_id = f"cp-{stamp}-{uuid.uuid4().hex[:6]}"
    ref = f"{CHECKPOINT_REF_PREFIX}{checkpoint_id}"

    upd = _run_git(git_root, "update-ref", ref, commit_sha)
    if upd.returncode != 0:
        raise CheckpointError(
            f"Failed to pin checkpoint ref {ref}: {upd.stderr.strip()}"
        )

    cp = GitCheckpoint(
        checkpoint_id=checkpoint_id,
        ref=ref,
        commit_sha=commit_sha,
        label=label.strip()[:120] or "manual",
        created_at=now.isoformat(),
        dirty=dirty,
        changed_files=changed_files[:100],
    )
    meta = _load_metadata(git_root)
    meta[checkpoint_id] = cp.to_dict()
    _save_metadata(git_root, meta)
    return cp


def list_checkpoints(
    repo_path: str | Path,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """List shadow checkpoints for ``repo_path`` newest-first."""
    git_root = _resolve_git_root(repo_path)
    proc = _run_git(
        git_root,
        "for-each-ref",
        "--sort=-creatordate",
        "--format=%(refname) %(objectname)",
        CHECKPOINT_REF_PREFIX,
    )
    if proc.returncode != 0:
        return []
    meta = _load_metadata(git_root)
    items: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        parts = line.strip().split(" ", 1)
        if len(parts) != 2:
            continue
        ref, sha = parts
        cp_id = ref.removeprefix(CHECKPOINT_REF_PREFIX)
        entry = meta.get(cp_id) or {
            "checkpoint_id": cp_id,
            "ref": ref,
            "commit_sha": sha,
            "label": "checkpoint",
            "created_at": "",
            "dirty": True,
            "changed_files": [],
        }
        entry["commit_sha"] = sha
        items.append(entry)
        if len(items) >= max(1, min(int(limit), 100)):
            break
    return items


def _validated_ref(checkpoint_id: str) -> str:
    clean = checkpoint_id.strip()
    if not _SAFE_ID_RE.match(clean):
        raise CheckpointError(f"Invalid checkpoint ID: {checkpoint_id!r}")
    return f"{CHECKPOINT_REF_PREFIX}{clean}"


def diff_checkpoint(
    repo_path: str | Path,
    checkpoint_id: str,
    *,
    max_chars: int = 20_000,
) -> dict[str, Any]:
    """Return the unified diff between ``checkpoint_id`` and the current working tree."""
    git_root = _resolve_git_root(repo_path)
    ref = _validated_ref(checkpoint_id)
    verify = _run_git(git_root, "rev-parse", "--verify", ref)
    if verify.returncode != 0:
        raise CheckpointError(f"Checkpoint not found: {checkpoint_id}")
    stat = _run_git(git_root, "diff", "--stat", ref)
    diff = _run_git(git_root, "diff", ref)
    diff_text = diff.stdout
    truncated = len(diff_text) > max_chars
    if truncated:
        diff_text = diff_text[:max_chars] + "\n... [diff truncated]"
    return {
        "checkpoint_id": checkpoint_id,
        "stat": stat.stdout.strip(),
        "diff": diff_text,
        "truncated": truncated,
    }


def restore_checkpoint(
    repo_path: str | Path,
    checkpoint_id: str,
) -> dict[str, Any]:
    """Restore tracked working-tree files back to ``checkpoint_id`` safely."""
    git_root = _resolve_git_root(repo_path)
    ref = _validated_ref(checkpoint_id)
    verify = _run_git(git_root, "rev-parse", "--verify", ref)
    if verify.returncode != 0:
        raise CheckpointError(f"Checkpoint not found: {checkpoint_id}")

    # Take an automatic pre-rollback safety checkpoint so undo itself is reversible!
    safety = create_checkpoint(git_root, label=f"pre-undo-{checkpoint_id}")

    proc = _run_git(git_root, "checkout", ref, "--", ".")
    if proc.returncode != 0:
        raise CheckpointError(
            f"Failed to restore checkpoint {checkpoint_id}: {proc.stderr.strip()}"
        )
    return {
        "restored_checkpoint_id": checkpoint_id,
        "safety_checkpoint_id": safety.checkpoint_id,
        "repo": str(git_root),
    }
