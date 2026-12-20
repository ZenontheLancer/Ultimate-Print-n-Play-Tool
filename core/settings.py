"""Persistent application settings, printer calibration profiles, and recent items."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
import sys
from typing import Callable, Optional


@dataclass
class PrinterProfile:
    name: str
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0
    default_paper: str = "A4 Dikey"
    default_dpi: int = 600
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PrinterProfile":
        return cls(
            name=str(d.get("name", "Varsayılan")),
            offset_x_mm=float(d.get("offset_x_mm", 0.0)),
            offset_y_mm=float(d.get("offset_y_mm", 0.0)),
            default_paper=str(d.get("default_paper", "A4 Dikey")),
            default_dpi=int(d.get("default_dpi", 600)),
            notes=str(d.get("notes", "")),
        )


DEFAULT_PROFILE_NAME = "Varsayılan (0, 0 mm)"


def _default_settings_path() -> str:
    if getattr(sys, "frozen", False):
        base = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "UltimatePnPStudio")
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "settings.json")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "settings.json")


class SettingsManager:
    """Thread-safe JSON-backed settings & live subscriber notifier."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or _default_settings_path()
        self._subscribers: list[Callable[[], None]] = []
        self._data: dict = {
            "version": 2,
            "language": "tr",
            "printer_profiles": [
                PrinterProfile(name=DEFAULT_PROFILE_NAME, offset_x_mm=0.0, offset_y_mm=0.0).to_dict()
            ],
            "last_dirs": {},
            "recent_items": [],
        }
        self.load()

    def load(self) -> None:
        if not os.path.isfile(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._data.update(raw)
        except Exception:
            pass
        # Guarantee at least default profile exists
        profs = self.list_profiles()
        if not profs:
            self._data["printer_profiles"] = [
                PrinterProfile(name=DEFAULT_PROFILE_NAME, offset_x_mm=0.0, offset_y_mm=0.0).to_dict()
            ]

    def save(self) -> None:
        try:
            parent = os.path.dirname(os.path.abspath(self.path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def subscribe(self, callback: Callable[[], None]) -> None:
        if callback not in self._subscribers:
            self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[], None]) -> None:
        self._subscribers = [cb for cb in self._subscribers if cb != callback]

    def _notify(self) -> None:
        alive: list[Callable[[], None]] = []
        for cb in list(self._subscribers):
            owner = getattr(cb, "__self__", None)
            if owner is not None and hasattr(owner, "winfo_exists"):
                try:
                    if not owner.winfo_exists():
                        continue
                except Exception:
                    continue
            alive.append(cb)
            try:
                cb()
            except Exception:
                pass
        self._subscribers = alive

    # ── UI Language ('tr' | 'en') ────────────────────────────────────────────
    def get_language(self) -> str:
        lang = str(self._data.get("language", "tr")).lower().strip()
        return lang if lang in ("tr", "en") else "tr"

    def set_language(self, lang: str) -> None:
        clean = "en" if str(lang).lower().strip().startswith("en") else "tr"
        if self._data.get("language") != clean:
            self._data["language"] = clean
            self.save()
            self._notify()

    # ── Printer Profiles ─────────────────────────────────────────────────────
    def list_profiles(self) -> list[PrinterProfile]:
        raw_list = self._data.get("printer_profiles", [])
        out: list[PrinterProfile] = []
        for item in raw_list:
            if isinstance(item, dict) and item.get("name"):
                out.append(PrinterProfile.from_dict(item))
        return out

    def get_profile(self, name: str) -> Optional[PrinterProfile]:
        for p in self.list_profiles():
            if p.name == name:
                return p
        return None

    def upsert_profile(self, profile: PrinterProfile) -> None:
        profs = self.list_profiles()
        replaced = False
        for i, p in enumerate(profs):
            if p.name == profile.name:
                profs[i] = profile
                replaced = True
                break
        if not replaced:
            profs.append(profile)
        self._data["printer_profiles"] = [p.to_dict() for p in profs]
        self.save()
        self._notify()

    def delete_profile(self, name: str) -> bool:
        if name == DEFAULT_PROFILE_NAME:
            return False
        profs = [p for p in self.list_profiles() if p.name != name]
        self._data["printer_profiles"] = [p.to_dict() for p in profs]
        self.save()
        self._notify()
        return True

    # ── Last Directories & Recent Items ──────────────────────────────────────
    def get_last_dir(self, key: str) -> str:
        d = self._data.get("last_dirs", {}).get(key, "")
        return d if (d and os.path.isdir(d)) else ""

    def set_last_dir(self, key: str, path: str) -> None:
        if not path:
            return
        folder = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
        if folder and os.path.isdir(folder):
            self._data.setdefault("last_dirs", {})[key] = folder
            self.save()

    def add_recent(self, module_id: str, path: str, label: Optional[str] = None) -> None:
        if not path:
            return
        entry = {
            "module": module_id,
            "path": os.path.abspath(path),
            "label": label or os.path.basename(path),
        }
        items = [
            it
            for it in self._data.get("recent_items", [])
            if not (it.get("module") == module_id and it.get("path") == entry["path"])
        ]
        items.insert(0, entry)
        self._data["recent_items"] = items[:8]
        self.save()
        self._notify()

    def get_recent(self) -> list[dict]:
        return [it for it in self._data.get("recent_items", []) if os.path.exists(it.get("path", ""))]


_SINGLETON: Optional[SettingsManager] = None


def get_settings() -> SettingsManager:
    global _SINGLETON
    if _SINGLETON is None:
        _SINGLETON = SettingsManager()
    return _SINGLETON
