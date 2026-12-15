from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

from companion.ingest.item_parser import is_poe2_item_text

CF_UNICODETEXT = 13

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE

    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL


def read_clipboard_text_win32() -> str | None:
    if sys.platform != "win32":
        return None
    if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None

    opened = False
    for _ in range(3):
        if _user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)

    if not opened:
        return None

    try:
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


class ClipboardWatcher:
    """Фоновый поток мониторинга буфера обмена Windows без инъекции клавиш."""

    def __init__(
        self,
        on_item_text: Callable[[str], None],
        poll_interval_sec: float = 0.12,
        debounce_sec: float = 1.5,
    ) -> None:
        self._on_item_text = on_item_text
        self._poll_interval = poll_interval_sec
        self._debounce_sec = debounce_sec
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_seq: int = 0
        self._last_text: str = ""
        self._last_ts: float = 0.0

    def start(self) -> None:
        if sys.platform != "win32":
            print("[ClipboardWatcher] Не-Windows платформа — авточтение буфера отключено.")
            return
        self._last_seq = int(_user32.GetClipboardSequenceNumber())
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="poe2-clipboard-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                seq = int(_user32.GetClipboardSequenceNumber())
                if seq != self._last_seq:
                    self._last_seq = seq
                    text = read_clipboard_text_win32()
                    now = time.monotonic()
                    if not text or not is_poe2_item_text(text):
                        continue
                    if text == self._last_text and (now - self._last_ts) < self._debounce_sec:
                        continue
                    self._last_text = text
                    self._last_ts = now
                    self._on_item_text(text)
            except Exception as exc:
                print(f"[ClipboardWatcher] Ошибка чтения буфера: {exc}")
            time.sleep(self._poll_interval)