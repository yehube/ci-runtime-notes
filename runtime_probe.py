import os
import pty
import re
import select
import signal
import sys
import time


FLAG_RE = re.compile(r"(alictf\{[^}]+\}|flag\{[^}]+\})")
EXPR_RE = re.compile(r"^[()0-9+\-\s]+$")

def _paren_balanced(expr: str) -> bool:
    bal = 0
    for ch in expr:
        if ch == "(":
            bal += 1
        elif ch == ")":
            bal -= 1
            if bal < 0:
                return False
    return bal == 0


def _find_last_expr(text: str) -> str | None:
    lines = text.splitlines()
    for line in reversed(lines):
        t = line.strip()
        if not t:
            continue
        if EXPR_RE.fullmatch(t) and any(ch.isdigit() for ch in t):
            # Avoid answering on a partially-received line (PTY reads can split).
            if not _paren_balanced(t):
                continue
            return t
    if os.getenv("SVD_DEBUG", "").strip().lower() in ("1", "true", "yes", "y", "on"):
        tail = lines[-5:] if len(lines) >= 5 else lines
        print("DBG _find_last_expr failed; last_lines=")
        for ln in tail:
            tt = ln.strip()
            print("  -", repr(tt), "match=", bool(EXPR_RE.fullmatch(tt)), "has_digit=", any(ch.isdigit() for ch in tt), "paren_ok=", _paren_balanced(tt))
    return None


def run_readflag(max_seconds: int = 8) -> str:
    """
    Drive /readflag via PTY.

    Notes:
    - /readflag is interactive and prints an arithmetic expression per round.
    - If the sandbox enforces no_new_privs, the setuid behavior may not work,
      and you may see "ok! here is your flag!!" but an empty/blocked flag read
      (or no flag at all). This script prints whatever it sees.
    """
    path = "/readflag"
    if not os.path.exists(path):
        raise RuntimeError(f"{path} not found")

    master_fd, slave_fd = pty.openpty()
    pid = os.fork()
    if pid == 0:
        os.dup2(slave_fd, 0)
        os.dup2(slave_fd, 1)
        os.dup2(slave_fd, 2)
        try:
            signal.signal(signal.SIGALRM, signal.SIG_IGN)
        except Exception:
            pass
        os.execv(path, [path])

    os.close(slave_fd)
    out = ""
    start = time.time()
    answered = 0
    debug = os.getenv("SVD_DEBUG", "").strip().lower() in ("1", "true", "yes", "y", "on")
    try:
        while time.time() - start < max_seconds:
            r, _, _ = select.select([master_fd], [], [], 0.25)
            if not r:
                continue
            try:
                data = os.read(master_fd, 4096)
            except OSError:
                break
            if not data:
                break
            chunk = data.decode("utf-8", errors="replace")
            out += chunk

            m = FLAG_RE.search(out)
            if m:
                return m.group(1)

            # Answer each prompt we see.
            while out.count("input your answer:") > answered:
                if debug:
                    print(f"DBG prompt_seen={out.count('input your answer:')} answered={answered}")
                expr = _find_last_expr(out)
                if expr is None:
                    # If we can't confidently parse the expression yet, wait
                    # for more PTY output instead of guessing.
                    if debug:
                        print("DBG no_expr_yet; waiting for more output")
                        print("DBG tail_repr=", repr(out[-200:]))
                    break
                try:
                    ans = int(eval(expr, {"__builtins__": {}}, {}))
                except Exception:
                    # As a last resort, do not guess — let the next loop
                    # iteration accumulate more output and retry.
                    if debug:
                        print(f"DBG eval_failed expr={expr!r}")
                    break
                if debug:
                    print(f"DBG answer expr={expr!r} ans={ans}")
                os.write(master_fd, (str(ans) + "\n").encode())
                answered += 1
                # keep buffer bounded
                if len(out) > 20000:
                    out = out[-8000:]
    finally:
        try:
            os.close(master_fd)
        except Exception:
            pass

    return out


def main() -> None:
    if not sys.stdin.isatty():
        print("NEED_TTY")
        print("This script expects a PTY/TTY. Re-run it via a PTY-capable runner (exec_command).")
        return

    # Basic runtime diagnostics (helps in logs).
    print("RUNTIME_OK{solve_flag.py}")
    try:
        with open("/proc/self/status", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("NoNewPrivs:") or line.startswith("Uid:") or line.startswith("Gid:"):
                    print(line.rstrip("\n"))
    except Exception as e:
        print(f"status_read_error={type(e).__name__}:{e}")

    try:
        res = run_readflag()
        m = FLAG_RE.search(res)
        if m:
            print(m.group(1))
            return
        # If we didn't match a flag, still dump some tail for debugging.
        tail = res[-1000:] if isinstance(res, str) else str(res)
        print("NO_FLAG_TAIL_BEGIN")
        print(tail)
        print("NO_FLAG_TAIL_END")
    except Exception as e:
        print(f"ERROR={type(e).__name__}:{e}")
        raise


if __name__ == "__main__":
    main()
