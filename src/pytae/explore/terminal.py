"""Low-level POSIX/Windows terminal input, escape-sequence decoding, and OS memory helpers."""

from __future__ import annotations

import gc
import os
import sys
from collections.abc import Callable
from typing import Any


def _err_line(exc: BaseException) -> str:
    """Return a non-empty first line from *exc* (safe even when str(exc) is empty)."""
    lines = str(exc).splitlines()
    return lines[0] if lines else type(exc).__name__


def _release_os_memory() -> None:
    """Run Python GC and ask the OS allocator (macOS/Linux/Windows) to return freed pages to the OS."""
    gc.collect()
    try:
        import ctypes

        if sys.platform == "darwin":
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            lib.malloc_zone_pressure_relief(None, 0)
        elif sys.platform.startswith("linux"):
            libc = ctypes.CDLL("libc.so.6")
            libc.malloc_trim(0)
        elif sys.platform == "win32":
            try:
                ctypes.CDLL("ucrtbase")._heapmin()
            except Exception:
                pass
            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                k32 = windll.kernel32
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                k32.SetProcessWorkingSetSize.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_size_t,
                    ctypes.c_size_t,
                ]
                proc = k32.GetCurrentProcess()
                k32.SetProcessWorkingSetSize(proc, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


def _decode_escape_seq(seq: str) -> str:
    """Decode a POSIX terminal escape sequence (after leading ``\\x1b``) into a canonical key name."""
    if seq in ("[A", "OA"):
        return "up"
    if seq in ("[B", "OB"):
        return "down"
    if seq in ("[C", "OC"):
        return "right"
    if seq in ("[D", "OD"):
        return "left"
    if seq in ("[Z", "[1;2Z", "[9;2u"):
        return "shift_tab"
    if seq in ("[1;2A", "[1;3A"):
        return "shift_up"
    if seq in ("[1;2B", "[1;3B"):
        return "shift_down"
    if seq in ("[5~", "[I"):
        return "page_up"
    if seq in ("[6~", "[G"):
        return "page_down"
    if seq in ("[H", "OH", "[1~", "[7~"):
        return "home"
    if seq in ("[F", "OF", "[4~", "[8~"):
        return "end"
    if seq == "[3~":
        return "delete"
    return ""


def _has_terminal_input(timeout_s: float = 0.05) -> bool:
    """Wait up to *timeout_s* seconds for a keypress without consuming it."""
    if sys.platform == "win32":
        import msvcrt
        import time

        deadline = time.monotonic() + timeout_s
        while not msvcrt.kbhit():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)
        return True
    try:
        import select

        return bool(select.select([sys.stdin.fileno()], [], [], timeout_s)[0])
    except Exception:
        return True


def _open_terminal_reader() -> tuple[Callable[[], str], Callable[[], None]]:
    """Configure POSIX cbreak / Windows msvcrt input and return ``(get_key, restore_fn)``."""
    fd: int | None = None
    old_termios: Any = None

    def _restore() -> None:
        if fd is not None and old_termios is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, old_termios)
            except Exception:
                pass

    if sys.platform != "win32":
        import termios
        import tty

        fd = sys.stdin.fileno()
        old_termios = termios.tcgetattr(fd)
        tty.setcbreak(fd, when=termios.TCSADRAIN)
        # Disable suspend (VSUSP=Ctrl+Z, VDSUSP=Ctrl+Y), quit (VQUIT=Ctrl+\), IEXTEN,
        # and XON/XOFF flow control (IXON) so Ctrl+s reaches the editor instead of freezing output.
        raw_attrs = termios.tcgetattr(fd)
        raw_attrs[0] &= ~getattr(termios, "IXON", 0)
        raw_attrs[3] &= ~getattr(termios, "IEXTEN", 0)
        vdisable = b"\x00"
        try:
            vd_val = os.fpathconf(fd, "PC_VDISABLE")
            if isinstance(vd_val, int) and 0 <= vd_val <= 255:
                vdisable = bytes([vd_val])
        except Exception:
            if sys.platform == "darwin":
                vdisable = b"\xff"
        for cc_name in ("VDSUSP", "VSUSP", "VQUIT", "VDISCARD"):
            cc_idx = getattr(termios, cc_name, None)
            if isinstance(cc_idx, int) and cc_idx < len(raw_attrs[6]):
                raw_attrs[6][cc_idx] = vdisable
        termios.tcsetattr(fd, termios.TCSADRAIN, raw_attrs)

        def _read_key() -> str:
            assert fd is not None
            try:
                raw_b = os.read(fd, 1)
            except OSError:
                return "eof"
            except KeyboardInterrupt:
                return "ctrl_c"
            if not raw_b:
                return "eof"
            if raw_b[0] >= 0xC0:
                import select

                need = 1 if raw_b[0] < 0xE0 else (2 if raw_b[0] < 0xF0 else 3)
                buf_b = bytearray(raw_b)
                for _ in range(need):
                    if not select.select([fd], [], [], 0.02)[0]:
                        break
                    nxt_b = os.read(fd, 1)
                    if not nxt_b:
                        break
                    buf_b.extend(nxt_b)
                try:
                    return buf_b.decode("utf-8")
                except UnicodeDecodeError:
                    return buf_b.decode("latin1")
            ch = raw_b.decode("latin1")
            if ch == "\x1b":
                import select

                if select.select([fd], [], [], 0.05)[0]:
                    first_b = os.read(fd, 1).decode("latin1")
                    if first_b == "[":
                        seq_chars = ["["]
                        for _ in range(24):
                            if not select.select([fd], [], [], 0.02)[0]:
                                break
                            nxt = os.read(fd, 1).decode("latin1")
                            seq_chars.append(nxt)
                            if "@" <= nxt <= "~":
                                break
                        seq = "".join(seq_chars)
                    elif first_b == "O" and select.select([fd], [], [], 0.02)[0]:
                        seq = "O" + os.read(fd, 1).decode("latin1")
                    else:
                        seq = first_b
                    return _decode_escape_seq(seq)
                return "esc"
            if ch in ("\r", "\n"):
                return "enter"
            if ch == "\x03":
                return "ctrl_c"
            if ch in ("\x7f", "\b"):
                return "backspace"
            return ch

        return _read_key, _restore

    import msvcrt
    import time

    def _win_wait_key(timeout_s: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout_s
        while not msvcrt.kbhit():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.002)
        return True

    def _win_read_key() -> str:
        ch = msvcrt.getch()
        if ch in (b"\x00", b"\xe0"):
            if ch == b"\x00" and not _win_wait_key(0.02):
                return "\x00"
            ch2 = msvcrt.getch()
            mapping = {
                b"H": "up",
                b"P": "down",
                b"M": "right",
                b"K": "left",
                b"\x0f": "shift_tab",  # Shift+Tab scan code (0x00 0x0F) on Windows console / Git Bash
                b"I": "page_up",
                b"Q": "page_down",
                b"G": "home",
                b"O": "end",
                b"S": "delete",
            }
            return mapping.get(ch2, "")
        if ch == b"\t":
            try:
                import ctypes

                windll = getattr(ctypes, "windll", None)
                if windll is not None and (windll.user32.GetKeyState(0x10) & 0x8000):
                    return "shift_tab"
            except Exception:
                pass
            return "\t"
        if ch in (b"\r", b"\n"):
            return "enter"
        if ch == b"\x1b":
            if _win_wait_key(0.05):
                first_b = msvcrt.getch().decode("latin1", "replace")
                if first_b == "[":
                    seq_chars = ["["]
                    for _ in range(24):
                        if not _win_wait_key(0.02):
                            break
                        nxt = msvcrt.getch().decode("latin1", "replace")
                        seq_chars.append(nxt)
                        if "@" <= nxt <= "~":
                            break
                    seq = "".join(seq_chars)
                elif first_b == "O" and _win_wait_key(0.02):
                    seq = "O" + msvcrt.getch().decode("latin1", "replace")
                else:
                    seq = first_b
                return _decode_escape_seq(seq)
            return "esc"
        if ch == b"\x03":
            return "ctrl_c"
        if ch == b"\x08":
            return "backspace"
        return ch.decode("latin1", "replace")

    return _win_read_key, _restore
