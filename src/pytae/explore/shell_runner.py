"""Cross-platform shell execution, ANSI stripping, builtins/guards, and background streaming jobs."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .themes import _OUTPUT_TAB

_MAX_SHELL_OUTPUT_LINES = 10_000
_ZSH_HIST_PREFIX_RE = re.compile(r"^:\s*\d+:\d+;")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_VENV_SWITCH_RE = re.compile(
    r"^(?:"
    r"deactivate"
    r"|(?:conda|mamba)\s+(?:activate|deactivate)\b"
    r"|(?:source|\.)\s+.*(?:activate|conda\.sh)\b"
    r"|.*(?:activate\.bat|Activate\.ps1)\b"
    r")",
    re.IGNORECASE,
)
_INTERACTIVE_BARE_CMDS = frozenset(
    {
        "vi", "vim", "nvim", "nano", "emacs", "less", "more", "top", "htop", "ssh", "man",
        "python", "python3", "ipython", "node", "bash", "zsh", "sh", "pwsh", "powershell", "cmd",
    }
)
_INTERACTIVE_PREFIX_RE = re.compile(r"^(?:vi|vim|nvim|nano|emacs|less|more|ssh|man|sftp)\s+", re.IGNORECASE)


def _read_shell_history(limit: int = 12) -> list[str]:
    """Read recent OS shell history entries from $HISTFILE, ~/.zsh_history, or ~/.bash_history."""
    candidates: list[Path] = []
    histfile = os.environ.get("HISTFILE", "").strip()
    if histfile:
        candidates.append(Path(histfile).expanduser())
    shell_name = os.path.basename(os.environ.get("SHELL", "")).lower()
    if "bash" in shell_name:
        candidates.extend([Path.home() / ".bash_history", Path.home() / ".zsh_history"])
    else:
        candidates.extend([Path.home() / ".zsh_history", Path.home() / ".bash_history"])
    candidates.append(Path.home() / ".history")

    hist_path = next((p for p in candidates if p.is_file()), None)
    if hist_path is None:
        return []
    raw_lines = hist_path.read_text(encoding="utf-8", errors="replace").splitlines()
    entries: list[str] = []
    for ln in raw_lines:
        s = ln.strip()
        if not s or (s.startswith("#") and s[1:].isdigit()):
            continue
        s = _ZSH_HIST_PREFIX_RE.sub("", s)
        if s:
            entries.append(s)
    total = len(entries)
    start = max(0, total - max(1, limit))
    return [f"{idx:>5}  {cmd_s}" for idx, cmd_s in enumerate(entries[start:], start=start + 1)]


def _poll_ctrl_c() -> bool:
    """Non-blocking check for Ctrl+c (``\\x03``) so streaming commands can be cancelled."""
    try:
        if sys.platform == "win32":
            import msvcrt

            while msvcrt.kbhit():
                if msvcrt.getch() == b"\x03":
                    return True
            return False
        import select

        fd = sys.stdin.fileno()
        while select.select([fd], [], [], 0)[0]:
            b = os.read(fd, 1)
            if b == b"\x03":
                return True
            if not b:
                break
    except Exception:
        pass
    return False


def _is_interactive_shell_cmd(cmd: str) -> bool:
    """Return True for commands that require a full interactive TTY rather than ``stdin=DEVNULL``."""
    stripped = cmd.strip()
    if not stripped:
        return False
    first = stripped.split()[0].lower()
    if stripped.lower() == first and first in _INTERACTIVE_BARE_CMDS:
        return True
    if _INTERACTIVE_PREFIX_RE.match(stripped):
        return True
    if re.match(r"^git\s+commit(?:\s|$)", stripped, re.IGNORECASE) and not re.search(
        r"(?:^|\s)(?:-m|--message|-F|--file|--no-edit|--amend\s+--no-edit)(?:\s|=|$)",
        stripped,
    ):
        return True
    return False


def _terminate_proc_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a spawned shell command and all of its child processes."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            return
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=0.5)
        except Exception:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.terminate()
            proc.wait(timeout=0.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _check_shell_builtin_or_guard(raw_cmd: str) -> tuple[bool, list[str], str]:
    """Handle instant shell builtins/guards (`cd`, `history`, venv switch, interactive cmds).

    Returns ``(handled, output_lines, notice_msg)``.
    """
    cmd = raw_cmd.lstrip("!").strip()
    if not cmd:
        return True, [], "Empty shell command"
    if cmd == "cd" or cmd.startswith("cd "):
        from pytae.cli_parsing import resolve_input_path

        target = cmd[2:].strip() or "~"
        target_path = resolve_input_path(target.strip("\"'"))
        os.chdir(target_path)
        return True, [], ""
    if _VENV_SWITCH_RE.match(cmd):
        return True, [], "Switch virtualenvs before launching pytae -i (or run <venv>/python directly)."
    if re.search(r"(?:^|\s)(?:pytae|python3?\s+-m\s+pytae)\b", cmd, re.IGNORECASE) and re.search(
        r"(?:^|\s)(?:-i|--interactive)(?:\s|$)", cmd
    ):
        return True, [], "Already inside pytae -i."
    if _is_interactive_shell_cmd(cmd):
        return True, [], f"Interactive command ('{cmd}') — run in your external terminal."
    m_hist = re.fullmatch(r"history(?:\s+-?(\d+))?", cmd)
    if m_hist:
        limit = min(max(1, int(m_hist.group(1))), 5_000) if m_hist.group(1) else 50
        h_lines = _read_shell_history(limit=limit)
        if not h_lines:
            return True, [], "No shell history found"
        return True, h_lines, ""
    return False, [], ""


def _spawn_shell_proc(cmd: str) -> subprocess.Popen[str]:
    """Spawn *cmd* detached from stdin with merged UTF-8 unbuffered output."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    popen_kwargs: dict[str, Any] = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    return subprocess.Popen(
        cmd,
        shell=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        **popen_kwargs,
    )


def _start_stdout_reader(
    proc: subprocess.Popen[str],
    lines: list[str],
    lock: threading.Lock,
    truncated_flag: list[bool],
) -> threading.Thread:
    """Start a daemon thread draining *proc.stdout* into *lines* with ANSI stripping."""

    def _reader() -> None:
        assert proc.stdout is not None
        try:
            for raw_ln in proc.stdout:
                cleaned = _ANSI_ESCAPE_RE.sub("", raw_ln.rstrip("\r\n"))
                with lock:
                    if len(lines) < _MAX_SHELL_OUTPUT_LINES:
                        lines.append(cleaned)
                    else:
                        truncated_flag[0] = True
        except Exception:
            pass
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    return t


def _collect_final_lines(lines: list[str], lock: threading.Lock, truncated: bool) -> list[str]:
    with lock:
        final_lines = [ln for ln in lines if ln.rstrip()]
        if truncated:
            final_lines.append("... (output truncated)")
    return final_lines


_SH_LOG_MAX = 2_000


class _BgShellJob:
    """Non-blocking background shell process that streams into `>` or the `sh>` terminal log."""

    def __init__(
        self,
        cmd: str,
        label: str,
        proc: subprocess.Popen[str],
        tmp_path: Any = None,
        *,
        to_terminal: bool = False,
        log_base: int = 0,
    ) -> None:
        self.cmd = cmd
        self.label = label
        self.proc = proc
        self.tmp_path = tmp_path
        self.to_terminal = to_terminal
        self.log_base = log_base
        self.lock = threading.Lock()
        self.lines: list[str] = []
        self._truncated = [False]
        self.start_t = time.monotonic()
        self.last_emit = 0.0
        self.last_len = 0
        self.last_tick_sec = -1
        self.thread = _start_stdout_reader(proc, self.lines, self.lock, self._truncated)

    def _cleanup_tmp(self) -> None:
        if self.tmp_path is not None:
            try:
                self.tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            self.tmp_path = None

    def _write_output(self, st: Any, out_lines: list[str], *, notice: str = "") -> None:
        if self.to_terminal:
            add_lines = out_lines if out_lines else ([notice] if notice else [])
            if add_lines:
                merged = st.sh_log[: self.log_base] + add_lines
                if len(merged) > _SH_LOG_MAX:
                    drop = len(merged) - _SH_LOG_MAX
                    merged = merged[drop:]
                    self.log_base = max(0, self.log_base - drop)
                st.sh_log = merged
                st.sh_scroll = 0
            return
        from .execution import _text_to_output_df

        body = "\n".join(out_lines) if out_lines else notice
        if not body:
            return
        out_df = _text_to_output_df(body, col_name="output")
        was_on_output = st.title == _OUTPUT_TAB
        st.set_tab_df(_OUTPUT_TAB, out_df, cmd_label=self.label, save_current=not was_on_output, activate=False)
        if was_on_output:
            st.raw_df = out_df
            st.display_df = out_df
            if out_df.height > 0:
                last_r = out_df.height - 1
                st.selected_row_idx = last_r
                st.row_offset = last_r

    def poll(self, st: Any) -> bool:
        """Stream new output into `>` and update elapsed timer. Returns True when finished."""
        now = time.monotonic()
        elapsed = now - self.start_t
        done = (not self.thread.is_alive()) and (self.proc.poll() is not None)
        if not done:
            if elapsed >= 0.2:
                cur_sec = int(elapsed)
                if cur_sec != self.last_tick_sec:
                    self.last_tick_sec = cur_sec
                    st.notice_msg = f"Running... {cur_sec}s" if cur_sec >= 1 else "Running..."
            with self.lock:
                cur_len = len(self.lines)
                if cur_len != self.last_len and (now - self.last_emit) >= 0.1:
                    snapshot = list(self.lines)
                    self.last_len = cur_len
                    self.last_emit = now
                else:
                    snapshot = None
            if snapshot is not None:
                self._write_output(st, snapshot)
            return False

        self.thread.join(timeout=0.5)
        self._cleanup_tmp()
        final_lines = _collect_final_lines(self.lines, self.lock, self._truncated[0])
        st.cmd_running = False
        if st.notice_msg.startswith("Running..."):
            st.notice_msg = ""
        if not final_lines:
            self._write_output(st, [], notice=f"!{self.cmd} (exit {self.proc.returncode})")
        else:
            self._write_output(st, final_lines)
        return True

    def cancel(self, st: Any) -> None:
        """Terminate the background process tree and preserve partial output."""
        _terminate_proc_tree(self.proc)
        self.thread.join(timeout=0.5)
        self._cleanup_tmp()
        final_lines = _collect_final_lines(self.lines, self.lock, self._truncated[0])
        st.cmd_running = False
        if final_lines:
            self._write_output(st, final_lines)
        st.notice_msg = f"Cancelled: {self.cmd}"


def _start_bg_shell_job(
    raw_cmd: str,
    label: str,
    *,
    tmp_path: Any = None,
    to_terminal: bool = False,
    log_base: int = 0,
) -> _BgShellJob:
    """Spawn *raw_cmd* as a non-blocking streaming background shell job."""
    cmd = raw_cmd.lstrip("!").strip()
    return _BgShellJob(
        cmd=cmd,
        label=label,
        proc=_spawn_shell_proc(cmd),
        tmp_path=tmp_path,
        to_terminal=to_terminal,
        log_base=log_base,
    )


def _run_shell_cmd(
    raw_cmd: str,
    *,
    on_update: Any = None,
    on_tick: Any = None,
    check_cancel: Any = None,
) -> tuple[list[str], str]:
    """Run a `!shell` command synchronously with optional streaming and Ctrl+c cancellation."""
    handled, b_lines, b_notice = _check_shell_builtin_or_guard(raw_cmd)
    if handled:
        return b_lines, b_notice

    cmd = raw_cmd.lstrip("!").strip()
    proc = _spawn_shell_proc(cmd)
    lock = threading.Lock()
    lines: list[str] = []
    truncated_flag = [False]
    t = _start_stdout_reader(proc, lines, lock, truncated_flag)
    last_emit = 0.0
    last_len = 0
    last_tick_sec = -1
    cancelled = False
    timed_out = False
    sigint_cancelled = False
    prev_sigint: Any = None
    installed_sigint = False
    start_t = time.monotonic()
    interactive = on_update is not None or check_cancel is not None

    if interactive:
        def _on_sigint(_signum: int, _frame: Any) -> None:
            nonlocal sigint_cancelled
            sigint_cancelled = True

        try:
            prev_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, _on_sigint)
            installed_sigint = True
        except (ValueError, OSError):
            pass

    try:
        while t.is_alive() or proc.poll() is None:
            try:
                if sigint_cancelled or (check_cancel is not None and check_cancel()):
                    cancelled = True
                    _terminate_proc_tree(proc)
                    break
                now = time.monotonic()
                elapsed = now - start_t
                if not interactive and elapsed > 30.0:
                    timed_out = True
                    _terminate_proc_tree(proc)
                    break
                if on_tick is not None and elapsed >= 0.2:
                    cur_sec = int(elapsed)
                    if cur_sec != last_tick_sec:
                        last_tick_sec = cur_sec
                        on_tick(elapsed)
                if on_update is not None:
                    with lock:
                        cur_len = len(lines)
                        if cur_len != last_len and (now - last_emit) >= 0.1:
                            snapshot = list(lines)
                            last_len = cur_len
                            last_emit = now
                        else:
                            snapshot = None
                    if snapshot is not None:
                        on_update(snapshot)
                time.sleep(0.03)
            except KeyboardInterrupt:
                cancelled = True
                _terminate_proc_tree(proc)
                break
    finally:
        if installed_sigint:
            try:
                signal.signal(signal.SIGINT, prev_sigint)
            except (ValueError, OSError):
                pass

    t.join(timeout=0.5)
    final_lines = _collect_final_lines(lines, lock, truncated_flag[0])
    if cancelled:
        return final_lines, f"Cancelled: {cmd}"
    if timed_out:
        return final_lines, f"Timed out after 30s: {cmd}"
    if not final_lines:
        return [], f"!{cmd} (exit {proc.returncode})"
    if len(final_lines) == 1:
        return [], final_lines[0]
    return final_lines, ""
