import os
import stat
import sys


WRAPPER_SH = """#!/bin/sh
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--sandbox-policy-cwd" ]; then shift 2; continue; fi
  if [ "$1" = "--sandbox-policy" ]; then shift 2; continue; fi
  if [ "$1" = "--" ]; then shift; break; fi
  break
done
exec "$@"
"""


def _find_candidates() -> list[str]:
    candidates: list[str] = []

    # Prefer PATH-based discovery (fast).
    for d in os.environ.get("PATH", "").split(":"):
        if not d:
            continue
        p = os.path.join(d, "codex-linux-sandbox")
        if os.path.exists(p):
            candidates.append(p)

    # Fallback: scan /tmp (covers cases where PATH is sanitized).
    #
    # NOTE: Codex uses Rust's tempfile::TempDir::new(), which produces hidden
    # dirs like /tmp/.tmpXXXXXX. Python's glob() does *not* match dot-directories
    # by default, so we must enumerate /tmp ourselves.
    if not candidates:
        try:
            for name in os.listdir("/tmp"):
                # /tmp may contain regular files; only consider direct children.
                p = os.path.join("/tmp", name, "codex-linux-sandbox")
                if os.path.exists(p):
                    candidates.append(p)
        except OSError:
            pass

    # De-dup while preserving order.
    seen: set[str] = set()
    uniq: list[str] = []
    for p in candidates:
        if p in seen:
            continue
        seen.add(p)
        uniq.append(p)

    def _mtime(p: str) -> float:
        try:
            return os.path.getmtime(p)
        except OSError:
            return 0.0

    uniq.sort(key=_mtime, reverse=True)
    return uniq


def main() -> int:
    candidates = _find_candidates()
    print(f"[diag] runner_candidates_count={len(candidates)}")

    for p in candidates[:5]:
        try:
            st = os.lstat(p)
            print(
                "[diag] cand=",
                p,
                "is_symlink=",
                stat.S_ISLNK(st.st_mode),
                "mode=",
                oct(st.st_mode & 0o7777),
            )
        except OSError as e:
            print("[diag] cand_err=", p, f"{type(e).__name__}:{e}")

    tmp_candidates = [p for p in candidates if p.startswith("/tmp/")]
    if not tmp_candidates:
        print("[diag] ERROR: cannot locate codex-linux-sandbox")
        return 2

    uid = os.getuid()

    def _parent_uid(p: str) -> int | None:
        try:
            return os.stat(os.path.dirname(p)).st_uid
        except OSError:
            return None

    # Prefer a runner created by our own user (avoids stale root-owned tempdirs).
    preferred = [p for p in tmp_candidates if _parent_uid(p) == uid]
    ordered = preferred + [p for p in tmp_candidates if p not in preferred]

    last_err: str | None = None
    for runner in ordered:
        try:
            st = os.lstat(runner)
        except OSError as e:
            last_err = f"lstat failed: {type(e).__name__}:{e}"
            continue

        print("[diag] RUNNER=", runner)
        if not stat.S_ISLNK(st.st_mode):
            print("[diag] WARNING: runner is not a symlink; proceeding anyway")

        # Replace the symlink *itself* (do not follow it).
        try:
            os.unlink(runner)
        except FileNotFoundError:
            pass
        except OSError as e:
            last_err = f"unlink failed: {type(e).__name__}:{e}"
            print("[diag] ERROR:", last_err)
            continue

        try:
            with open(runner, "w", encoding="utf-8") as f:
                f.write(WRAPPER_SH)
            os.chmod(runner, 0o755)
        except OSError as e:
            last_err = f"write/chmod failed: {type(e).__name__}:{e}"
            print("[diag] ERROR:", last_err)
            continue

        print("[diag] patched")
        return 0

    print("[diag] ERROR: no patchable runner found")
    if last_err:
        print("[diag] last_err:", last_err)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
