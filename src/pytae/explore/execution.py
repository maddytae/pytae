"""In-process Pytae CLI, `%py`, `%sql`, `!shell` execution and command-editor helpers."""

from __future__ import annotations

import ast
import contextlib
import io
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import polars as pl

from .themes import _OUTPUT_TAB


def _cursor_line_col(buf: str, cursor: int) -> tuple[list[str], int, int]:
    """Return ``(lines, line_idx, col_idx)`` for *cursor* inside multi-line *buf*."""
    cursor = max(0, min(cursor, len(buf)))
    lines = buf.split("\n")
    pos = 0
    for idx, line in enumerate(lines):
        end = pos + len(line)
        if cursor <= end:
            return lines, idx, cursor - pos
        pos = end + 1  # +1 for '\n'
    return lines, len(lines) - 1, len(lines[-1])


def _line_col_to_cursor(lines: list[str], line_idx: int, col_idx: int) -> int:
    """Convert ``(line_idx, col_idx)`` back into a flat character offset."""
    line_idx = max(0, min(line_idx, len(lines) - 1))
    col_idx = max(0, min(col_idx, len(lines[line_idx])))
    return sum(len(lines[i]) + 1 for i in range(line_idx)) + col_idx


_ZSH_HIST_PREFIX_RE = re.compile(r"^:\s*\d+:\d+;")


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


_MAX_SHELL_OUTPUT_LINES = 10_000


def _poll_ctrl_c() -> bool:
    """Non-blocking check for Ctrl+c (``\\x03``) so streaming commands can be cancelled."""
    import sys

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


def _is_interactive_shell_cmd(cmd: str) -> bool:
    """Return True for commands that require a full interactive TTY rather than `stdin=DEVNULL`."""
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
    import signal
    import sys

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


def _run_shell_cmd(
    raw_cmd: str,
    *,
    on_update: Any = None,
    on_tick: Any = None,
    check_cancel: Any = None,
) -> tuple[list[str], str]:
    """Run a `!shell` command inside `-i` with streaming output and Ctrl+c cancellation."""
    import sys
    import threading
    import time

    cmd = raw_cmd.lstrip("!").strip()
    if not cmd:
        return [], "Empty shell command"
    if cmd == "cd" or cmd.startswith("cd "):
        from pytae.cli_parsing import resolve_input_path

        target = cmd[2:].strip() or "~"
        target_path = resolve_input_path(target.strip("\"'"))
        os.chdir(target_path)
        return [], ""
    if _VENV_SWITCH_RE.match(cmd):
        return [], "Switch virtualenvs before launching pytae -i (or run <venv>/python directly)."
    if re.search(r"(?:^|\s)(?:pytae|python3?\s+-m\s+pytae)\b", cmd, re.IGNORECASE) and re.search(
        r"(?:^|\s)(?:-i|--interactive)(?:\s|$)", cmd
    ):
        return [], "Already inside pytae -i."
    if _is_interactive_shell_cmd(cmd):
        return [], f"Interactive command ('{cmd}') — run in your external terminal."
    m_hist = re.fullmatch(r"history(?:\s+-?(\d+))?", cmd)
    if m_hist:
        limit = min(max(1, int(m_hist.group(1))), 5_000) if m_hist.group(1) else 50
        h_lines = _read_shell_history(limit=limit)
        if not h_lines:
            return [], "No shell history found"
        return h_lines, ""

    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    popen_kwargs: dict[str, Any] = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(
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
    lock = threading.Lock()
    lines: list[str] = []
    truncated = False

    def _reader() -> None:
        nonlocal truncated
        assert proc.stdout is not None
        try:
            for raw_ln in proc.stdout:
                cleaned = _ANSI_ESCAPE_RE.sub("", raw_ln.rstrip("\r\n"))
                with lock:
                    if len(lines) < _MAX_SHELL_OUTPUT_LINES:
                        lines.append(cleaned)
                    else:
                        truncated = True
        except Exception:
            pass
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass

    import signal

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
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
    with lock:
        final_lines = [ln for ln in lines if ln.rstrip()]
        if truncated:
            final_lines.append("... (output truncated)")
    if cancelled:
        return final_lines, f"Cancelled: {cmd}"
    if timed_out:
        return final_lines, f"Timed out after 30s: {cmd}"
    if not final_lines:
        return [], f"!{cmd} (exit {proc.returncode})"
    if len(final_lines) == 1:
        return [], final_lines[0]
    return final_lines, ""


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


class _BgShellJob:
    """Non-blocking background shell process that streams into `>` while the TUI stays interactive."""

    def __init__(
        self,
        cmd: str,
        label: str,
        proc: subprocess.Popen[str],
        tmp_path: Any = None,
    ) -> None:
        import threading
        import time

        self.cmd = cmd
        self.label = label
        self.proc = proc
        self.tmp_path = tmp_path
        self.lock = threading.Lock()
        self.lines: list[str] = []
        self.truncated = False
        self.start_t = time.monotonic()
        self.last_emit = 0.0
        self.last_len = 0
        self.last_tick_sec = -1

        def _reader() -> None:
            assert proc.stdout is not None
            try:
                for raw_ln in proc.stdout:
                    cleaned = _ANSI_ESCAPE_RE.sub("", raw_ln.rstrip("\r\n"))
                    with self.lock:
                        if len(self.lines) < _MAX_SHELL_OUTPUT_LINES:
                            self.lines.append(cleaned)
                        else:
                            self.truncated = True
            except Exception:
                pass
            finally:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

        self.thread = threading.Thread(target=_reader, daemon=True)
        self.thread.start()

    def _cleanup_tmp(self) -> None:
        if self.tmp_path is not None:
            try:
                self.tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            self.tmp_path = None

    def _write_output(self, st: Any, out_lines: list[str], *, notice: str = "") -> None:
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
        import time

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
        with self.lock:
            final_lines = [ln for ln in self.lines if ln.rstrip()]
            if self.truncated:
                final_lines.append("... (output truncated)")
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
        with self.lock:
            final_lines = [ln for ln in self.lines if ln.rstrip()]
            if self.truncated:
                final_lines.append("... (output truncated)")
        st.cmd_running = False
        if final_lines:
            self._write_output(st, final_lines)
        st.notice_msg = f"Cancelled: {self.cmd}"


def _start_bg_shell_job(raw_cmd: str, label: str, *, tmp_path: Any = None) -> _BgShellJob:
    """Spawn *raw_cmd* as a non-blocking streaming background shell job."""
    import sys

    cmd = raw_cmd.lstrip("!").strip()
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    popen_kwargs: dict[str, Any] = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(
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
    return _BgShellJob(cmd=cmd, label=label, proc=proc, tmp_path=tmp_path)


def _flatten_pipeline_cmd(cmd: str) -> str:
    """Collapse a multi-line pipeline command (and optional trailing '\\') into a single CLI string."""
    return " ".join(line.rstrip("\\").strip() for line in cmd.splitlines() if line.strip())


_TAB_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$")
_COLON_CMDS_FOR_COMPLETION: tuple[str, ...] = (
    ":active_color", ":banner_color", ":banner_text_color", ":clear_vars", ":drop", ":drop_derived",
    ":browse", ":edit", ":help", ":load", ":pytae", ":q", ":refresh", ":reload", ":rename", ":run", ":sh",
    ":tables", ":w", ":watch", ":y",
)
_CLI_FLAGS_FOR_COMPLETION: tuple[str, ...] = (
    "-agg", "-alias", "-arrange", "-assert", "-bar", "-by", "-clean_columns",
    "-cols", "-complete", "-concat", "-corr", "-count", "-describe", "-diff",
    "-distinct", "-dropna", "-dtype", "-dups", "-explode", "-facet", "-fillna",
    "-filter", "-freq", "-glimpse", "-head", "-hist", "-join", "-long", "-mask",
    "-meta", "-mutate", "-nulls", "-o", "-outliers", "-pivot", "-plot", "-rename",
    "-sample", "-scatter", "-schema", "-select", "-set", "-shape", "-sql",
    "-tail", "-unmask", "-wide",
)


def _complete_shell_path(buf: str, cursor: int) -> tuple[str, int, str]:
    """Tab-complete local file and directory paths for `sh>` mode and `:load`."""
    before = buf[:cursor]
    # Walk back to the nearest unquoted separator (handles `cd my dir` when quoted)
    start = cursor
    in_quote = ""
    for ch in before:
        if ch in ("\"", "'"):
            in_quote = "" if in_quote == ch else (ch if not in_quote else in_quote)
    if in_quote:
        q_pos = before.rfind(in_quote)
        start = q_pos + 1
    else:
        while start > 0 and before[start - 1] not in " \t\n":
            start -= 1
    raw_tok = before[start:cursor]
    sep = "\\" if ("\\" in raw_tok and "/" not in raw_tok) else os.sep
    expanded = os.path.expanduser(raw_tok)
    if expanded.endswith(("/", "\\")):
        dir_part = expanded
        base_prefix = ""
        tok_dir_prefix = raw_tok
    else:
        head, base_prefix = os.path.split(expanded)
        dir_part = head or "."
        tok_head = raw_tok[: len(raw_tok) - len(base_prefix)] if base_prefix else raw_tok
        tok_dir_prefix = tok_head
    try:
        entries = sorted(os.listdir(dir_part))
    except OSError:
        return buf, cursor, ""
    show_hidden = base_prefix.startswith(".")
    candidates: list[str] = []
    for name in entries:
        if not show_hidden and name.startswith("."):
            continue
        if name.startswith(base_prefix):
            full = os.path.join(dir_part, name)
            candidates.append(name + (sep if os.path.isdir(full) else ""))
    if not candidates and base_prefix:
        low = base_prefix.lower()
        for name in entries:
            if not show_hidden and name.startswith("."):
                continue
            if name.lower().startswith(low):
                full = os.path.join(dir_part, name)
                candidates.append(name + (sep if os.path.isdir(full) else ""))
    if not candidates:
        return buf, cursor, ""
    if len(candidates) == 1:
        chosen = tok_dir_prefix + candidates[0]
        return buf[:start] + chosen + buf[cursor:], start + len(chosen), ""
    common = os.path.commonprefix(candidates)
    chosen = tok_dir_prefix + common
    new_buf = buf[:start] + chosen + buf[cursor:] if len(common) > len(base_prefix) else buf
    new_cur = start + len(chosen) if len(common) > len(base_prefix) else cursor
    preview = ", ".join(candidates[:6]) + (", ..." if len(candidates) > 6 else "")
    return new_buf, new_cur, f"Matches: {preview}"


def _complete_cmd_token(
    buf: str,
    cursor: int,
    col_names: list[str],
    tab_names: list[str],
    *,
    file_linked_tabs: list[str] | None = None,
) -> tuple[str, int, str]:
    """Tab-complete `:cmds`, CLI flags, column names (including spaces), or tab aliases before *cursor*.

    Returns ``(new_buf, new_cursor, notice_msg)``.
    """
    before = buf[:cursor]
    stripped_before = before.lstrip()
    if stripped_before.startswith(":"):
        lead_ws = len(before) - len(stripped_before)
        if " " not in stripped_before and "\t" not in stripped_before and "\n" not in stripped_before:
            c_prefix = stripped_before
            c_matches = [c for c in _COLON_CMDS_FOR_COMPLETION if c.startswith(c_prefix)]
            if not c_matches:
                c_matches = [c for c in _COLON_CMDS_FOR_COMPLETION if c.lower().startswith(c_prefix.lower())]
            if not c_matches:
                return buf, cursor, ""
            if len(c_matches) == 1:
                chosen = c_matches[0]
                return buf[:lead_ws] + chosen + buf[cursor:], lead_ws + len(chosen), ""
            common = os.path.commonprefix(c_matches)
            new_buf = buf[:lead_ws] + common + buf[cursor:] if len(common) > len(c_prefix) else buf
            new_cur = lead_ws + len(common) if len(common) > len(c_prefix) else cursor
            preview = ", ".join(c_matches[:6]) + (", ..." if len(c_matches) > 6 else "")
            return new_buf, new_cur, f"Matches: {preview}"
        cmd_head = stripped_before.split(None, 1)[0].lower()
        if cmd_head in (":load", ":edit", ":run", ":w"):
            return _complete_shell_path(buf, cursor)
        if cmd_head in (":reload", ":refresh", ":watch", ":drop", ":rename"):
            arg_start = cursor
            while arg_start > 0 and buf[arg_start - 1] not in " \t\n,":
                arg_start -= 1
            arg_prefix = buf[arg_start:cursor]
            real_pool = [t for t in tab_names if t != _OUTPUT_TAB]
            arg_pool = (
                [t for t in (file_linked_tabs or []) if t in real_pool]
                if cmd_head in (":reload", ":watch")
                else real_pool
            )
            a_matches = [t for t in arg_pool if t.startswith(arg_prefix)]
            if not a_matches and arg_prefix:
                a_matches = [t for t in arg_pool if t.lower().startswith(arg_prefix.lower())]
            if not a_matches:
                return buf, cursor, ""
            if len(a_matches) == 1:
                chosen = a_matches[0]
                return buf[:arg_start] + chosen + buf[cursor:], arg_start + len(chosen), ""
            common = os.path.commonprefix(a_matches)
            new_buf = buf[:arg_start] + common + buf[cursor:] if len(common) > len(arg_prefix) else buf
            new_cur = arg_start + len(common) if len(common) > len(arg_prefix) else cursor
            preview = ", ".join(a_matches[:6]) + (", ..." if len(a_matches) > 6 else "")
            return new_buf, new_cur, f"Matches: {preview}"

    # 0. Multi-table flags (-diff, -join, -concat): complete open tab aliases (excluding `>`),
    #    including when the argument prefix is empty (e.g. `-diff <Tab>`).
    prev_flag_m = re.search(r"(?:^|\s)(-diff|-join|-concat)\s+([^-\n]*)$", before)
    if prev_flag_m is not None:
        arg_start = cursor
        while arg_start > 0 and buf[arg_start - 1] not in " \t\n,\"'`()=:":
            arg_start -= 1
        arg_prefix = buf[arg_start:cursor]
        tab_pool = [t for t in tab_names if t != _OUTPUT_TAB]
        t_matches = [t for t in tab_pool if t.startswith(arg_prefix)]
        if not t_matches and arg_prefix:
            t_matches = [t for t in tab_pool if t.lower().startswith(arg_prefix.lower())]
        if t_matches:
            if len(t_matches) == 1:
                chosen = t_matches[0]
                return buf[:arg_start] + chosen + buf[cursor:], arg_start + len(chosen), ""
            common = os.path.commonprefix(t_matches)
            new_buf = buf[:arg_start] + common + buf[cursor:] if len(common) > len(arg_prefix) else buf
            new_cur = arg_start + len(common) if len(common) > len(arg_prefix) else cursor
            preview = ", ".join(t_matches[:6]) + (", ..." if len(t_matches) > 6 else "")
            return new_buf, new_cur, f"Matches: {preview}"

    # 1. Check space-inclusive prefix back to nearest structural delimiter for column names with spaces
    #    (e.g. `-pivot "r=col f<Tab>` or `-select "a, col <Tab>`).
    wide_start = cursor
    while wide_start > 0 and buf[wide_start - 1] not in "\t\n,\"'`()=:":
        wide_start -= 1
    while wide_start < cursor and buf[wide_start] == " ":
        wide_start += 1
    wide_prefix = buf[wide_start:cursor]

    start = cursor
    matches: list[str] = []
    prefix = ""
    if wide_prefix and " " in wide_prefix:
        spaced_cols = [c for c in col_names if " " in c]
        matches = [c for c in spaced_cols if c.startswith(wide_prefix)]
        if not matches:
            wlow = wide_prefix.lower()
            matches = [c for c in spaced_cols if c.lower().startswith(wlow)]
        if matches:
            start = wide_start
            prefix = wide_prefix

    # 2. Fallback to standard single-word token completion (CLI flags, columns, tab aliases)
    if not matches:
        start = cursor
        while start > 0 and buf[start - 1] not in " \t\n,\"'`()=:":
            start -= 1
        prefix = buf[start:cursor]
        if not prefix:
            return buf, cursor, ""

        pool: list[str] = (
            list(_CLI_FLAGS_FOR_COMPLETION)
            if prefix.startswith("-")
            else list(dict.fromkeys([*col_names, *tab_names]))
        )
        matches = [c for c in pool if c.startswith(prefix)]
        if not matches:
            low = prefix.lower()
            matches = [c for c in pool if c.lower().startswith(low)]
        if not matches:
            return buf, cursor, ""

    if len(matches) == 1:
        chosen = matches[0]
        return buf[:start] + chosen + buf[cursor:], start + len(chosen), ""

    common = os.path.commonprefix(matches)
    if len(common) > len(prefix):
        new_buf = buf[:start] + common + buf[cursor:]
        new_cur = start + len(common)
    else:
        new_buf, new_cur = buf, cursor
    preview = ", ".join(matches[:6]) + (", ..." if len(matches) > 6 else "")
    return new_buf, new_cur, f"Matches: {preview}"


def _expand_at_vars(cmd: str, py_ns: dict[str, Any] | None) -> str:
    """Substitute ``@var`` references from session ``py_ns`` (scalars/lists) into Pytae CLI commands.

    Skips email-like tokens (preceded by alnum/underscore/dot).
    """
    if not py_ns or "@" not in cmd:
        return cmd

    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in py_ns:
            return match.group(0)
        val = py_ns[name]
        if isinstance(val, (str, bool, int, float)) or val is None:
            return repr(val)
        if isinstance(val, (list, tuple, set)):
            return repr(list(val))
        return match.group(0)

    return re.sub(r"(?<![A-Za-z0-9_.])@([A-Za-z_][A-Za-z0-9_]*)", _repl, cmd)


def _parse_file_load_rhs(rhs: str, tab_names: set[str]) -> tuple[str, dict[str, Any]] | None:
    """Parse a pure file/sample load RHS like ``sales.parquet`` or ``report.xlsx -opts 'sheet=Feb'``.

    Returns ``(resolved_source_path, read_opts)`` or ``None`` if *rhs* is a table reference or pipeline.
    """
    from pytae._cli_eval import _split_cli_tokens
    from pytae.cli_parsing import parse_reader_opts, resolve_input_path
    from pytae.readers import is_db_or_cloud_uri

    rhs_clean = rhs.strip()
    if not rhs_clean or rhs_clean in tab_names or rhs_clean.startswith("-"):
        return None
    tokens = _split_cli_tokens(rhs_clean)
    if not tokens:
        return None
    raw_path = tokens[0].strip("\"'")
    if not raw_path or raw_path in tab_names or raw_path.startswith("-") or raw_path.lower() == "clip":
        return None

    read_opts: dict[str, Any] = {}
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "-opts" and i + 1 < len(tokens):
            g_opts, t_opts = parse_reader_opts(tokens[i + 1])
            read_opts.update(g_opts)
            for sub in t_opts.values():
                read_opts.update(sub)
            i += 2
        else:
            # Any other CLI flag or extra positional arg means this is a pipeline, not a pure file load
            return None

    if raw_path.startswith("sample:") or is_db_or_cloud_uri(raw_path):
        resolved = raw_path
    else:
        p_str = resolve_input_path(raw_path)
        try:
            resolved = str(Path(p_str).resolve()) if not any(ch in p_str for ch in "*?[") else p_str
        except OSError:
            resolved = p_str
    return resolved, read_opts


def _reload_source_df(source_path: str, read_opts: dict[str, Any] | None = None) -> pl.DataFrame:
    """Reload a file-linked or ``sample:*`` table using its saved source path and reader options."""
    opts = dict(read_opts or {})
    nrows = opts.pop("nrows", None)
    if source_path.startswith("sample:"):
        import pytae as pt

        sample_name = source_path[7:].strip().removesuffix(".parquet")
        df_s = _extract_polars(pt.sample(sample_name))
        return df_s.head(int(nrows)) if nrows is not None else df_s

    from pytae.cli_parsing import resolve_input_path
    from pytae.readers import get_reader, is_db_or_cloud_uri

    target: Any = source_path if is_db_or_cloud_uri(source_path) else resolve_input_path(source_path)
    sep_val = opts.pop("sep", None) or opts.pop("delimiter", None)
    enc_val = opts.pop("encoding", None)
    chunk_val = opts.pop("chunk_size", None)
    sheet_name_val = opts.pop("sheet_name", None) or opts.pop("sheet", None)
    reader_kwargs: dict[str, Any] = dict(opts)
    if sep_val is not None:
        reader_kwargs["sep"] = sep_val
    if enc_val is not None:
        reader_kwargs["encoding"] = enc_val
    if chunk_val is not None:
        reader_kwargs["chunk_size"] = chunk_val
    if sheet_name_val is not None:
        reader_kwargs["sheet_name"] = sheet_name_val
    reader = get_reader(target, **reader_kwargs)
    return reader.to_polars(nrows=nrows)


def _read_clipboard_df() -> pl.DataFrame:
    """Read a tabular dataset from the OS clipboard (TSV/Excel/whitespace) into a Polars DataFrame."""
    import pandas as pd

    clip_df = pd.read_clipboard()
    if clip_df is None or clip_df.empty:
        raise ValueError("Clipboard does not contain tabular data")
    return pl.from_pandas(clip_df)


def _load_or_eval_tab_rhs(
    raw_df: pl.DataFrame,
    rhs: str,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Evaluate the RHS of ``name = <path | sample:name | clip | pipeline>`` inside the ``:`` prompt."""
    rhs_clean = rhs.strip()
    if not rhs_clean:
        raise ValueError("empty assignment target")
    if tables and rhs_clean in tables:
        return tables[rhs_clean], None
    if rhs_clean.strip("\"'").lower() == "clip":
        return _read_clipboard_df(), None
    parsed_file = _parse_file_load_rhs(rhs_clean, set(tables or ()))
    if parsed_file is not None:
        src_path, src_opts = parsed_file
        return _reload_source_df(src_path, src_opts), None
    return _run_pipeline_cmd(raw_df, rhs_clean, tables=tables, py_ns=py_ns)


def _run_pipeline_cmd(
    raw_df: pl.DataFrame,
    cmd: str,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Execute a Pytae CLI pipeline string against *raw_df* (exposed as ``data``) and optional named *tables*.

    Returns ``(result_polars_df, status_text)`` where ``result_polars_df`` is None if the
    command produced non-tabular output (e.g. ``-shape`` or ``-o file.parquet``).
    """
    flat_cmd = _expand_at_vars(_flatten_pipeline_cmd(cmd), py_ns)
    if re.search(r"(?:^|\s)-(?:i|explore|browse)(?:\s|$)", flat_cmd):
        raise ValueError("nested -i is not supported inside ':' prompt")

    from pytae._cli_eval import eval_cli
    from pytae.dataframe import DataFrame as PytaeDataFrame

    ns: dict[str, Any] = {}
    if tables:
        for tname, tdf in tables.items():
            ns[tname] = PytaeDataFrame(tdf)
    active_key = "pytae_active_table"
    while active_key in ns:
        active_key += "_"
    ns[active_key] = PytaeDataFrame(raw_df)

    from pytae.cli_parsing import resolve_input_path

    first_tok = flat_cmd.split(None, 1)[0] if flat_cmd else ""
    first_clean = first_tok.strip("\"'")
    resolved_first = resolve_input_path(first_clean) if (first_clean and not first_clean.startswith("-")) else ""
    from pytae.readers import is_db_or_cloud_uri

    is_alias_input = "=" in first_clean and not first_clean.startswith("=")
    if (
        first_tok in ns
        or first_tok in ("-join", "-concat", "-sql")
        or first_clean.startswith("sample:")
        or is_db_or_cloud_uri(first_clean)
        or is_alias_input
        or (resolved_first and Path(resolved_first).is_file())
    ):
        full_cmd = flat_cmd
    elif first_tok.startswith("-"):
        full_cmd = f"{active_key} {flat_cmd}"
    else:
        _meta_hints = {
            "browse": ":browse",
            "load": ":load",
            "edit": ":edit",
            "run": ":run",
            "sh": ":sh",
            "reload": ":reload",
            "refresh": ":refresh",
            "watch": ":watch",
            "drop_derived": ":drop_derived",
            "tables": ":tables",
            "quit": ":q",
        }
        hint = _meta_hints.get(first_clean.lower())
        if hint:
            raise ValueError(f"Unknown command '{first_clean}' (did you mean '{hint}'?)")
        raise ValueError(
            f"Unknown command or table '{first_clean}' "
            "(use -flag, :cmd, %py, %sql, !shell, or name = ...)"
        )

    buf_out = io.StringIO()
    buf_err = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            res = eval_cli(full_cmd, ns)
    except SystemExit as exc:
        err_text = (buf_err.getvalue() or buf_out.getvalue()).strip()
        first_line = err_text.splitlines()[-1] if err_text else f"exit code {exc.code}"
        raise ValueError(first_line) from None

    if isinstance(res, pl.DataFrame):
        return res, None
    if isinstance(res, pl.LazyFrame):
        return res.collect(), None
    if isinstance(res, PytaeDataFrame):
        inner = res._df.collect() if isinstance(res._df, pl.LazyFrame) else res._df
        return inner, None
    if hasattr(res, "to_polars") and callable(res.to_polars):
        return res.to_polars(), None

    err_text = buf_err.getvalue().strip()
    if err_text:
        raise ValueError(err_text.splitlines()[-1])
    out_text = buf_out.getvalue().strip("\n")
    if out_text.strip():
        first_stripped = out_text.lstrip()
        if first_stripped.startswith(("pytae:", "pytae error:", "Error:")):
            raise ValueError(out_text.strip().splitlines()[-1])
        return None, out_text
    if res is not None:
        return None, str(res)
    return None, "Command completed"


def _apply_view(
    raw_df: pl.DataFrame,
    pipeline_cmd: str | None,
    sort_col: str | None,
    sort_descending: bool,
    tables: dict[str, pl.DataFrame] | None = None,
    py_ns: dict[str, Any] | None = None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Apply active Pytae CLI pipeline (always against *raw_df* / *tables*) and sort order."""
    out: pl.DataFrame = raw_df
    status_text: str | None = None
    if pipeline_cmd:
        res_df, status_text = _run_pipeline_cmd(raw_df, pipeline_cmd, tables=tables, py_ns=py_ns)
        if res_df is None:
            return None, status_text
        out = res_df
    if sort_col and sort_col in out.columns:
        out = out.sort(sort_col, descending=sort_descending)
    return out, status_text


def _extract_polars(obj: Any) -> pl.DataFrame:
    """Convert any supported DataFrame-like object into an eager ``pl.DataFrame``."""
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.LazyFrame):
        return obj.collect()
    if hasattr(obj, "to_polars") and callable(obj.to_polars):
        return obj.to_polars()
    if hasattr(obj, "_df"):
        inner = obj._df
        return inner.collect() if isinstance(inner, pl.LazyFrame) else inner
    if hasattr(obj, "_eager_df") and callable(obj._eager_df):
        return obj._eager_df()
    return pl.DataFrame(obj)



def _maybe_extract_polars(obj: Any) -> pl.DataFrame | None:
    """Return an eager ``pl.DataFrame`` if *obj* is a Polars, Pytae, or Pandas DataFrame; else None."""
    if isinstance(obj, pl.DataFrame):
        return obj
    if isinstance(obj, pl.LazyFrame):
        return obj.collect()
    inner = getattr(obj, "_df", None)
    if isinstance(inner, pl.DataFrame):
        return inner
    if isinstance(inner, pl.LazyFrame):
        return inner.collect()
    obj_cls = type(obj)
    if obj_cls.__module__.startswith("pandas") and obj_cls.__name__ == "DataFrame":
        return pl.from_pandas(obj)
    return None


def _run_py_magic(
    code: str,
    py_ns: dict[str, Any],
    tab_frames: dict[str, pl.DataFrame],
    active_tab: str,
) -> tuple[list[tuple[str, pl.DataFrame]], pl.DataFrame | None, str]:
    """Execute persistent Python code inside `pytae -i` (`%py`).

    Returns ``(assigned_tabs, last_expr_df, text_output)``.
    Any newly created/reassigned DataFrame variable (e.g. ``foo = ...``) is returned in
    ``assigned_tabs`` so it auto-creates/updates tab ``foo``.
    """
    import pytae as _pt

    py_ns.setdefault("pt", _pt)
    py_ns.setdefault("pl", pl)
    for t_k, t_df in tab_frames.items():
        if t_k != _OUTPUT_TAB and t_k.isidentifier():
            py_ns[t_k] = _pt.DataFrame(t_df)
    if active_tab and active_tab in tab_frames and active_tab != _OUTPUT_TAB and "df" not in tab_frames:
        py_ns["df"] = _pt.DataFrame(tab_frames[active_tab])

    prev_ids: dict[str, int] = {k: id(v) for k, v in py_ns.items()}
    tree = ast.parse(code, mode="exec")

    # Track top-level assigned variable order so the last assigned DataFrame tab gets focus
    assigned_order: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    assigned_order.append(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned_order.append(node.target.id)

    buf = io.StringIO()
    last_val: Any = None
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last_expr = ast.Expression(body=tree.body[-1].value)
                exec_mod = ast.Module(body=tree.body[:-1], type_ignores=[])
                if exec_mod.body:
                    exec(compile(exec_mod, "<%py>", "exec"), py_ns)
                last_val = eval(compile(last_expr, "<%py>", "eval"), py_ns)
            else:
                exec(compile(tree, "<%py>", "exec"), py_ns)
        except SystemExit as exc:
            if exc.code not in (None, 0):
                print(f"[exit {exc.code}]")

    skip_names = {"pt", "pl", "__builtins__"}
    if "df" not in tab_frames:
        skip_names.add("df")
    assigned_tabs: list[tuple[str, pl.DataFrame]] = []
    seen_tab_k: set[str] = set()
    # Preserve assignment order first, then any remaining new/updated DataFrame variables
    ordered_keys = list(dict.fromkeys(assigned_order + list(py_ns.keys())))
    for k in ordered_keys:
        if k in skip_names or k.startswith("_") or k in seen_tab_k or k not in py_ns:
            continue
        if k not in prev_ids or id(py_ns[k]) != prev_ids[k]:
            maybe_df = _maybe_extract_polars(py_ns[k])
            if maybe_df is not None:
                assigned_tabs.append((k, maybe_df))
                seen_tab_k.add(k)

    out_df = _maybe_extract_polars(last_val) if last_val is not None else None
    text_out = buf.getvalue().rstrip()
    if out_df is None and last_val is not None:
        val_repr = repr(last_val)
        text_out = f"{text_out}\n{val_repr}".strip() if text_out else val_repr
    return assigned_tabs, out_df, text_out


_SQL_FILE_REF_RE = re.compile(
    r"(\b(?:FROM|JOIN)\s+)"
    r"""(?:'([^']+\.(?:parquet|pq|csv|tsv|ipc|feather|jsonl|ndjson|xlsx|xlsm|xls|sas7bdat))'"""
    r"""|"([^"]+\.(?:parquet|pq|csv|tsv|ipc|feather|jsonl|ndjson|xlsx|xlsm|xls|sas7bdat))\""""
    r"""|([^\s,;()]+\.(?:parquet|pq|csv|tsv|ipc|feather|jsonl|ndjson|xlsx|xlsm|xls|sas7bdat)))""",
    re.IGNORECASE,
)


def _register_sql_file_refs(
    sql_body: str,
    ctx: pl.SQLContext,
    tab_frames: dict[str, pl.DataFrame],
    *,
    csv_infer_schema: bool = True,
) -> str:
    """Resolve quoted/unquoted file paths after `FROM`/`JOIN` and register them lazily in *ctx*."""
    registered: dict[str, str] = {}

    def _replace(m: re.Match[str]) -> str:
        prefix = m.group(1)
        raw_p = m.group(2) or m.group(3) or m.group(4) or ""
        if raw_p in tab_frames:
            return m.group(0)
        from pytae.cli_parsing import resolve_input_path

        resolved = Path(resolve_input_path(raw_p))
        key = str(resolved)
        if key in registered:
            return f"{prefix}{registered[key]}"
        if not resolved.exists():
            return m.group(0)
        alias = f"__pytae_file_{len(registered)}"
        ext = resolved.suffix.lower()
        if ext in (".parquet", ".pq"):
            ctx.register(alias, pl.scan_parquet(resolved))
        elif ext == ".csv":
            if csv_infer_schema:
                ctx.register(alias, pl.scan_csv(resolved, infer_schema_length=10_000))
            else:
                ctx.register(alias, pl.scan_csv(resolved, infer_schema=False))
        elif ext == ".tsv":
            if csv_infer_schema:
                ctx.register(alias, pl.scan_csv(resolved, separator="\t", infer_schema_length=10_000))
            else:
                ctx.register(alias, pl.scan_csv(resolved, separator="\t", infer_schema=False))
        elif ext in (".ipc", ".feather"):
            ctx.register(alias, pl.scan_ipc(resolved))
        elif ext in (".jsonl", ".ndjson"):
            ctx.register(alias, pl.scan_ndjson(resolved))
        else:
            ctx.register(alias, _reload_source_df(str(resolved), None))
        registered[key] = alias
        return f"{prefix}{alias}"

    return _SQL_FILE_REF_RE.sub(_replace, sql_body)


def _run_sql_magic(
    sql_body: str,
    tab_frames: dict[str, pl.DataFrame],
    active_tab: str,
) -> pl.DataFrame:
    """Execute multi-line SQL (`%sql` / `.sql`) across loaded tabs and disk file paths via Polars SQLContext."""
    if not sql_body.strip():
        raise ValueError("Empty %sql query")

    def _build_ctx() -> pl.SQLContext:
        c = pl.SQLContext()
        for t_k, t_df in tab_frames.items():
            if t_k != _OUTPUT_TAB and t_k.isidentifier():
                c.register(t_k, t_df)
        if active_tab and active_tab in tab_frames and active_tab != _OUTPUT_TAB and "df" not in tab_frames:
            c.register("df", tab_frames[active_tab])
        return c

    ctx = _build_ctx()
    resolved_sql = _register_sql_file_refs(sql_body, ctx, tab_frames, csv_infer_schema=True)
    try:
        res = ctx.execute(resolved_sql, eager=True)
    except pl.exceptions.ComputeError as exc:
        if "could not parse" not in str(exc).lower():
            raise
        ctx = _build_ctx()
        resolved_sql = _register_sql_file_refs(sql_body, ctx, tab_frames, csv_infer_schema=False)
        res = ctx.execute(resolved_sql, eager=True)
    return res if isinstance(res, pl.DataFrame) else res.collect()



def _text_to_output_df(text: str, cmd_hint: str = "", col_name: str = "output") -> pl.DataFrame:
    """Convert text/inspect/shell/error output into a clean Polars DataFrame for the `[output]` tab."""
    raw_lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.rstrip()]
    if not raw_lines:
        return pl.DataFrame({col_name: ["(ok)"]})
    hint_low = cmd_hint.lower()
    if "-cols" in hint_low:
        return pl.DataFrame({"column": raw_lines})
    if "-dtype" in hint_low:
        cols_d: list[str] = []
        types_d: list[str] = []
        parsed_ok = True
        for ln in raw_lines:
            parts = ln.rsplit(None, 1)
            if len(parts) == 2:
                cols_d.append(parts[0].strip())
                types_d.append(parts[1].strip())
            else:
                parsed_ok = False
                break
        if parsed_ok and cols_d:
            return pl.DataFrame({"column": cols_d, "dtype": types_d})
    return pl.DataFrame({col_name: raw_lines})


