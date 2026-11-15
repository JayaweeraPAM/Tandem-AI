"""Git isolation: one worktree + branch per agent, merge to the base branch when validated,
checkpoint tags for rollback. Thin wrappers over the git CLI; every call returns real exit codes."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import List, Tuple

STATE_DIR = ".tandem"
IGNORE = [".tandem/", "node_modules/", "__pycache__/", "*.pyc", ".venv/", "venv/", "dist-ssr/",
          "test-results/", "*.sqlite", "*.sqlite3", "*.db"]


class GitError(Exception):
    pass


def git(cwd, *args, check: bool = True, raw: bool = False) -> Tuple[int, str]:
    try:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
    except FileNotFoundError:
        raise GitError("git is not installed or not on PATH")
    out = (r.stdout or "") + (r.stderr or "")
    if not raw:
        out = out.strip()
    if check and r.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({r.returncode}): {out[:400]}")
    return r.returncode, out


class Repo:
    """The build folder as a git repo. `base` is the branch validated work is merged into."""

    def __init__(self, root):
        self.root = Path(root)
        self.base = "main"
        self._lock = threading.RLock()            # merges and worktree changes are serialised
        self._checkpoints = 0

    # -- setup ---------------------------------------------------------------------------
    def init(self) -> None:
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            fresh = not (self.root / ".git").exists()
            if fresh:
                code, _ = git(self.root, "init", "-b", "main", check=False)
                if code != 0:
                    git(self.root, "init")
                    git(self.root, "checkout", "-b", "main", check=False)
            git(self.root, "config", "user.name", "Tandem AI")
            git(self.root, "config", "user.email", "tandem@localhost")
            git(self.root, "config", "core.autocrlf", "false")
            git(self.root, "config", "core.longpaths", "true", check=False)
            gi = self.root / ".gitignore"
            have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
            missing = [x for x in IGNORE if x not in have]
            if missing:
                gi.write_text("\n".join(have + missing) + "\n", encoding="utf-8")
            (self.root / STATE_DIR).mkdir(exist_ok=True)
            git(self.root, "add", "-A")
            code, _ = git(self.root, "rev-parse", "--verify", "HEAD", check=False)
            if code != 0 or self.dirty(self.root):
                git(self.root, "commit", "-m", "Baseline before the multi-agent run", "--allow-empty")
            _, name = git(self.root, "rev-parse", "--abbrev-ref", "HEAD")
            self.base = name.strip() or "main"
            _, tags = git(self.root, "tag", "--list", "checkpoint-*")
            self._checkpoints = len([t for t in tags.splitlines() if t.strip()])

    def dirty(self, cwd) -> bool:
        _, out = git(cwd, "status", "--porcelain")
        return bool(out.strip())

    # -- worktrees -------------------------------------------------------------------------
    def wt_path(self, agent: str) -> Path:
        return self.root / STATE_DIR / "wt" / agent

    def branch(self, agent: str) -> str:
        return f"agent/{agent}"

    def add_worktree(self, agent: str, fresh: bool = True) -> Path:
        """Create (or recreate) the agent's worktree from the current base."""
        with self._lock:
            path = self.wt_path(agent)
            if path.exists() and not fresh:
                return path
            self.remove_worktree(agent)
            path.parent.mkdir(parents=True, exist_ok=True)
            git(self.root, "worktree", "add", "-B", self.branch(agent), str(path), self.base)
            return path

    def remove_worktree(self, agent: str) -> None:
        with self._lock:
            path = self.wt_path(agent)
            if path.exists():
                git(self.root, "worktree", "remove", "--force", str(path), check=False)
                if path.exists():
                    shutil.rmtree(path, ignore_errors=True)
            git(self.root, "worktree", "prune", check=False)

    # -- changes ----------------------------------------------------------------------------
    def uncommitted(self, wt) -> List[str]:
        # raw: the two status columns may start with a space, which strip() would eat
        _, out = git(wt, "status", "--porcelain", "-uall", raw=True)
        paths = []
        for line in out.splitlines():
            if len(line) > 3:
                p = line[3:].strip().strip('"')
                if " -> " in p:
                    p = p.split(" -> ", 1)[1]
                paths.append(p.replace("\\", "/"))
        return paths

    def changed_vs_base(self, wt) -> List[str]:
        """Every path this branch changed relative to the base (committed or not)."""
        _, out = git(wt, "diff", "--name-only", f"{self.base}...HEAD", check=False)
        committed = [p.strip().replace("\\", "/") for p in out.splitlines() if p.strip()]
        return sorted(set(committed) | set(self.uncommitted(wt)))

    def revert_paths(self, wt, paths: List[str]) -> None:
        for p in paths:
            code, _ = git(wt, "ls-files", "--error-unmatch", p, check=False)
            if code == 0:
                git(wt, "checkout", "HEAD", "--", p, check=False)
            else:
                try:
                    os.remove(Path(wt) / p)
                except OSError:
                    pass

    def commit_all(self, wt, message: str) -> bool:
        with self._lock:
            git(wt, "add", "-A")
            if not self.dirty(wt):
                return False
            git(wt, "commit", "-m", message)
            return True

    def diff_stat(self, agent: str) -> str:
        _, out = git(self.root, "diff", "--stat", f"{self.base}...{self.branch(agent)}", check=False)
        return out

    def diff_text(self, agent: str, limit: int = 6000) -> str:
        _, out = git(self.root, "diff", f"{self.base}...{self.branch(agent)}", check=False)
        return out if len(out) <= limit else out[:limit] + f"\n... [{len(out) - limit} more characters]"

    # -- merging ------------------------------------------------------------------------------
    def merge_to_base(self, agent: str, message: str) -> Tuple[bool, List[str]]:
        """Merge the agent's branch into the base branch. On conflict the merge is aborted and the
        conflicting paths are returned; the base is left untouched."""
        with self._lock:
            if self.dirty(self.root):
                git(self.root, "add", "-A")
                git(self.root, "commit", "-m", "Orchestrator: save workspace state", check=False)
            code, out = git(self.root, "merge", "--no-ff", "-m", message, self.branch(agent), check=False)
            if code == 0:
                return True, []
            _, conf = git(self.root, "diff", "--name-only", "--diff-filter=U", check=False)
            git(self.root, "merge", "--abort", check=False)
            files = [c.strip() for c in conf.splitlines() if c.strip()]
            return False, files or [out[:300]]

    def merge_base_into(self, wt) -> Tuple[bool, List[str]]:
        """Bring the latest base into an agent's worktree (used when a soft dependency hands off)."""
        with self._lock:
            git(wt, "add", "-A")
            if self.dirty(wt):
                git(wt, "commit", "-m", "Work in progress before merging the base", check=False)
            code, out = git(wt, "merge", "--no-ff", "-m", f"Merge {self.base} into branch", self.base,
                            check=False)
            if code == 0:
                return True, []
            _, conf = git(wt, "diff", "--name-only", "--diff-filter=U", check=False)
            git(wt, "merge", "--abort", check=False)
            files = [c.strip() for c in conf.splitlines() if c.strip()]
            return False, files or [out[:300]]

    # -- checkpoints ------------------------------------------------------------------------------
    def checkpoint(self, label: str) -> str:
        with self._lock:
            self._checkpoints += 1
            name = f"checkpoint-{self._checkpoints:02d}-{label}"
            git(self.root, "tag", "-f", name)
            return name

    def tag(self, name: str) -> None:
        git(self.root, "tag", "-f", name)

    def checkpoints(self) -> List[str]:
        _, out = git(self.root, "tag", "--list", "checkpoint-*", "--sort=creatordate")
        return [t.strip() for t in out.splitlines() if t.strip()]

    def rollback(self, tag: str) -> None:
        """One-click rollback of the base branch to a checkpoint."""
        with self._lock:
            git(self.root, "checkout", self.base)
            git(self.root, "reset", "--hard", tag)

    def head(self) -> str:
        _, out = git(self.root, "rev-parse", "--short", "HEAD")
        return out.strip()
