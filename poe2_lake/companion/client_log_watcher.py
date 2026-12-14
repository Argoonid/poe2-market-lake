from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RE_LEVEL_UP = re.compile(
    r":\s+(?P<name>[^:\[\]]+?)\s+\((?P<cls>[^)]+)\)\s+is now level\s+(?P<lvl>\d+)\b"
)
RE_ZONE_ENTER = re.compile(r":\s+You have entered\s+(?P<zone>.+?)\.\s*$")

DEFAULT_LOG_CANDIDATES: tuple[str, ...] = (
    r"C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2\logs\Client.txt",
    r"D:\SteamLibrary\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"E:\SteamLibrary\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"F:\SteamLibrary\steamapps\common\Path of Exile 2\logs\Client.txt",
    r"D:\Games\Path of Exile 2\logs\Client.txt",
    r"F:\Games\Path of Exile 2\logs\Client.txt",
)

ENDGAME_ZONE_MARKERS = ("hideout", "ziggurat refuge", "atlas", "realmgate", "map")


def find_client_log(configured_path: str | None) -> Path | None:
    if configured_path:
        p = Path(configured_path.strip().strip('"'))
        if p.is_file():
            return p
    for raw in DEFAULT_LOG_CANDIDATES:
        p = Path(raw)
        if p.is_file():
            return p
    return None


def infer_stage(level: int | None = None, zone: str | None = None) -> str | None:
    if zone:
        z_low = zone.lower()
        if any(m in z_low for m in ENDGAME_ZONE_MARKERS) and (level is None or level >= 62):
            return "endgame"
    if level is None:
        return None
    if level < 16:
        return "act_1"
    if level < 30:
        return "act_2"
    if level < 45:
        return "act_3"
    if level < 56:
        return "act_4"
    if level < 65:
        return "campaign_late"
    return "endgame"


class ClientLogWatcher:
    """Безопасный read-only наблюдатель файла Client.txt (уровень, класс, зона)."""

    def __init__(
        self,
        log_path: Path,
        on_event: Callable[[dict[str, Any]], None],
        poll_interval_sec: float = 0.75,
        bootstrap_bytes: int = 512_000,
    ) -> None:
        self.log_path = log_path
        self._on_event = on_event
        self._poll_interval = poll_interval_sec
        self._bootstrap_bytes = bootstrap_bytes
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset: int = 0

    def start(self) -> None:
        if not self.log_path.is_file():
            return
        self._bootstrap_recent()
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name="poe2-client-log-watcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _bootstrap_recent(self) -> None:
        """Читает хвост Client.txt на старте, чтобы сразу подхватить последний уровень и зону."""
        try:
            size = self.log_path.stat().st_size
            start_pos = max(0, size - self._bootstrap_bytes)
            with self.log_path.open("rb") as fh:
                fh.seek(start_pos)
                chunk = fh.read()
                self._offset = fh.tell()

            text = chunk.decode("utf-8", errors="replace")
            lines = text.splitlines()
            if start_pos > 0 and lines:
                lines = lines[1:]  # отбрасываем обрезанную первую строку

            last_lvl_ev: dict[str, Any] | None = None
            last_zone: str | None = None

            for line in lines:
                if m := RE_LEVEL_UP.search(line):
                    lvl = int(m.group("lvl"))
                    last_lvl_ev = {
                        "char_name": m.group("name").strip(),
                        "class_name": m.group("cls").strip(),
                        "level": lvl,
                        "stage": infer_stage(level=lvl),
                    }
                elif m := RE_ZONE_ENTER.search(line):
                    last_zone = m.group("zone").strip()

            if last_lvl_ev or last_zone:
                merged: dict[str, Any] = dict(last_lvl_ev or {})
                if last_zone:
                    merged["zone"] = last_zone
                    inferred = infer_stage(level=merged.get("level"), zone=last_zone)
                    if inferred:
                        merged["stage"] = inferred
                self._on_event(merged)
        except Exception as exc:
            print(f"[ClientLogWatcher] Ошибка чтения хвоста лога: {exc}")

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if not self.log_path.is_file():
                    time.sleep(self._poll_interval)
                    continue
                size = os.path.getsize(self.log_path)
                if size < self._offset:
                    self._offset = 0
                if size > self._offset:
                    with self.log_path.open("rb") as fh:
                        fh.seek(self._offset)
                        chunk = fh.read()
                        self._offset = fh.tell()
                    for line in chunk.decode("utf-8", errors="replace").splitlines():
                        self._parse_line(line)
            except Exception as exc:
                print(f"[ClientLogWatcher] Ошибка tail-цикла: {exc}")
            time.sleep(self._poll_interval)

    def _parse_line(self, line: str) -> None:
        if m := RE_LEVEL_UP.search(line):
            lvl = int(m.group("lvl"))
            self._on_event(
                {
                    "char_name": m.group("name").strip(),
                    "class_name": m.group("cls").strip(),
                    "level": lvl,
                    "stage": infer_stage(level=lvl),
                }
            )
        elif m := RE_ZONE_ENTER.search(line):
            zone = m.group("zone").strip()
            self._on_event({"zone": zone, "stage": infer_stage(zone=zone)})