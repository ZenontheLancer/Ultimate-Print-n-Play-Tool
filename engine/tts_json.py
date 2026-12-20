"""Tabletop Simulator (.json) Save / Mod Deck Parser.

Recursively inspects Tabletop Simulator JSON saves/mods to extract every CustomDeck:
- Grid dimensions (NumWidth x NumHeight)
- FaceURL & BackURL metadata
- Exact per-slot card names (Nickname mapped via CardID % 100)
- Card copy counts (useful for generating Proxy Maker decklists!)
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from typing import Any


@dataclass
class TtsDeckInfo:
    deck_id: str
    title: str
    num_width: int
    num_height: int
    face_url: str = ""
    back_url: str = ""
    back_is_hidden: bool = False
    unique_back: bool = False
    card_names: dict[int, str] = field(default_factory=dict)     # 0-based slot_idx -> Nickname
    card_counts: dict[int, int] = field(default_factory=dict)    # 0-based slot_idx -> copy count

    @property
    def summary_label(self) -> str:
        named = len(self.card_names)
        total = sum(self.card_counts.values())
        return f"[{self.deck_id}] {self.title}  —  {self.num_width}×{self.num_height} ({named} isim, {total} kart)"


def _url_tail(url: str) -> str:
    if not url:
        return ""
    clean = url.split("?")[0].rstrip("/")
    part = clean.rsplit("/", 1)[-1]
    return part[:36] if part else ""


def parse_tts_json_data(data: Any) -> list[TtsDeckInfo]:
    """Parse an already-decoded TTS JSON object into a list of unique TtsDeckInfo records."""
    decks: dict[str, TtsDeckInfo] = {}

    def _register_custom_deck(deck_id_str: str, meta: dict, parent_title: str) -> None:
        if not isinstance(meta, dict):
            return
        nw = max(1, min(30, int(meta.get("NumWidth", 10) or 10)))
        nh = max(1, min(30, int(meta.get("NumHeight", 7) or 7)))
        face = str(meta.get("FaceURL", "") or "")
        back = str(meta.get("BackURL", "") or "")
        key = f"{deck_id_str}|{face}"
        if key not in decks:
            title = parent_title.strip() or _url_tail(face) or f"Deste #{deck_id_str}"
            decks[key] = TtsDeckInfo(
                deck_id=deck_id_str,
                title=title,
                num_width=nw,
                num_height=nh,
                face_url=face,
                back_url=back,
                back_is_hidden=bool(meta.get("BackIsHidden", False)),
                unique_back=bool(meta.get("UniqueBack", False)),
            )

    def _record_card(card_obj: dict, deck_id_to_key: dict[str, str]) -> None:
        cid = card_obj.get("CardID")
        if cid is None:
            return
        try:
            cid_int = int(cid)
        except Exception:
            return
        did = str(cid_int // 100)
        slot = cid_int % 100
        key = deck_id_to_key.get(did)
        if not key:
            # Fallback: match any registered deck with this deck_id
            for k, d in decks.items():
                if d.deck_id == did:
                    key = k
                    break
        if not key or key not in decks:
            return
        deck = decks[key]
        deck.card_counts[slot] = deck.card_counts.get(slot, 0) + 1
        nick = str(card_obj.get("Nickname", "") or "").strip()
        if nick and slot not in deck.card_names:
            deck.card_names[slot] = nick

    def _walk(node: Any, inherited_map: dict[str, str]) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_map)
            return
        if not isinstance(node, dict):
            return

        local_map = dict(inherited_map)
        parent_nick = str(node.get("Nickname", "") or "").strip()

        cdeck = node.get("CustomDeck")
        if isinstance(cdeck, dict):
            for did_raw, meta in cdeck.items():
                did_s = str(did_raw)
                _register_custom_deck(did_s, meta, parent_nick)
                face = str(meta.get("FaceURL", "") or "") if isinstance(meta, dict) else ""
                local_map[did_s] = f"{did_s}|{face}"

        # Card object itself (either standalone or inside ContainedObjects)
        if "CardID" in node and str(node.get("Name", "")).startswith("Card"):
            _record_card(node, local_map)

        # Recurse into ObjectStates, ContainedObjects, States
        for child_key in ("ObjectStates", "ContainedObjects"):
            child = node.get(child_key)
            if isinstance(child, list):
                _walk(child, local_map)
        states = node.get("States")
        if isinstance(states, dict):
            for st_obj in states.values():
                _walk(st_obj, local_map)

    _walk(data, {})

    # Sort richest decks first (most named cards / highest card count)
    out = list(decks.values())
    out.sort(key=lambda d: (len(d.card_names), sum(d.card_counts.values())), reverse=True)
    return out


def parse_tts_json_file(json_path: str) -> list[TtsDeckInfo]:
    """Load and parse a Tabletop Simulator .json save or workshop mod file."""
    if not json_path or not os.path.isfile(json_path):
        raise FileNotFoundError(f"TTS JSON dosyası bulunamadı: {json_path}")
    with open(json_path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    return parse_tts_json_data(data)


def format_decklist_txt(deck: TtsDeckInfo, fallback_stems: dict[int, str] | None = None) -> str:
    """Format a Proxy-Maker-compatible decklist string ('3 Fireball\\n2 Shield\\n...')."""
    lines: list[str] = []
    for slot in sorted(deck.card_counts.keys()):
        cnt = deck.card_counts[slot]
        name = deck.card_names.get(slot) or (fallback_stems.get(slot) if fallback_stems else None) or str(slot + 1)
        lines.append(f"{cnt} {name}")
    return "\n".join(lines)
