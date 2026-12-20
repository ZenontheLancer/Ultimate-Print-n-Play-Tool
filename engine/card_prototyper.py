"""CSV Card Prototyper & Batch Card Renderer Engine (Modül 9).

Turns a CSV spreadsheet (Excel ';' or standard ',') or in-app card table into crisp
300 DPI printable card PNGs + a Proxy-Maker-compatible decklist.txt:
- 3 clean layout themes: 'classic' (TCG), 'minimal' (ink-saving playtest), 'dark' (modern studio)
- Turkish Unicode word-wrapping, title bar, cost badge, type strip, artwork frame, stats footer
- Flexible Turkish/English CSV column mapping + named color shortcuts
- Parallel ThreadPoolExecutor PNG batch export
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from dataclasses import dataclass
import os
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageOps

from core.image_utils import fit_image_to_rect, load_truetype_font
from core.theme import hex_to_rgb
from engine.sheet_splitter import sanitize_filename


PROTO_CARD_SIZES_MM: dict[str, tuple[float, float]] = {
    "Standart Poker / TCG (63.5 × 88.9 mm)": (63.5, 88.9),
    "Bridge / Avrupa (57.0 × 89.0 mm)":      (57.0, 89.0),
    "Mini Euro (45.0 × 68.0 mm)":            (45.0, 68.0),
    "Tarot (70.0 × 120.0 mm)":               (70.0, 120.0),
    "Kare (70.0 × 70.0 mm)":                 (70.0, 70.0),
}

COLOR_NAME_MAP: dict[str, str] = {
    "kırmızı": "#C93B3B", "kirmizi": "#C93B3B", "red": "#C93B3B",
    "mavi": "#2A6FBB", "blue": "#2A6FBB",
    "yeşil": "#2B8A5B", "yesil": "#2B8A5B", "green": "#2B8A5B",
    "sarı": "#C8951E", "sari": "#C8951E", "yellow": "#C8951E", "amber": "#C8951E",
    "mor": "#7B4BB7", "purple": "#7B4BB7",
    "turuncu": "#D46B27", "orange": "#D46B27",
    "turkuaz": "#1E96A8", "cyan": "#1E96A8",
    "gri": "#5C6373", "gray": "#5C6373", "grey": "#5C6373",
    "siyah": "#2B2E38", "black": "#2B2E38",
}


@dataclass
class CardSpec:
    name: str
    card_type: str = ""
    cost: str = ""
    text: str = ""
    footer: str = ""
    qty: int = 1
    color: str = "#2A6FBB"
    image_path: str = ""


@dataclass
class PrototypeConfig:
    size_name: str = "Standart Poker / TCG (63.5 × 88.9 mm)"
    theme_mode: str = "classic"      # 'classic' | 'minimal' | 'dark'
    dpi: int = 300
    show_art_placeholder: bool = True


def resolve_card_color(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return "#2A6FBB"
    if s in COLOR_NAME_MAP:
        return COLOR_NAME_MAP[s]
    if s.startswith("#") and len(s) in (4, 7):
        return s
    return "#2A6FBB"


def sample_cards() -> list[CardSpec]:
    """Return a ready-to-test 6-card Turkish fantasy playtest deck."""
    return [
        CardSpec(
            name="Ateş Topu",
            card_type="Büyü • Saldırı",
            cost="3",
            text="Seçtiğin bir hedefe 4 hasar ver. Eğer bu tur başka bir büyü oynadıysan +1 ek hasar ver.",
            footer="HASAR: 4  •  NADİR",
            qty=3,
            color="#C93B3B",
        ),
        CardSpec(
            name="Kalkan Duvarı",
            card_type="Savunma • Tepki",
            cost="2",
            text="Sana gelen bir saldırıdan 3 hasar engelle ve destenden 1 kart çek.",
            footer="ZIRH: +3  •  YAYGIN",
            qty=3,
            color="#2A6FBB",
        ),
        CardSpec(
            name="Şifa İksiri",
            card_type="Eşya • Tek Kullanım",
            cost="1",
            text="Can puanını 3 artır ve üzerindeki tüm zehir etkilerini temizle.",
            footer="ŞİFA: +3  •  YAYGIN",
            qty=2,
            color="#2B8A5B",
        ),
        CardSpec(
            name="Gölge Suikastçı",
            card_type="Birim • Gizli",
            cost="4",
            text="İlk vuruş. Rakipte zırh yoksa verdiği hasar iki katına çıkar.",
            footer="SALDIRI: 3  |  CAN: 2",
            qty=2,
            color="#7B4BB7",
        ),
        CardSpec(
            name="Altın Pusula",
            card_type="Eşya • Kalıntı",
            cost="2",
            text="Her turun başında destenin en üstündeki 2 karta bak; 1'ini eline al, diğerini alta koy.",
            footer="KALICI  •  EFSANEVİ",
            qty=1,
            color="#C8951E",
        ),
        CardSpec(
            name="Ejderha Nefesi",
            card_type="Büyü • Alan",
            cost="5",
            text="Masadaki TÜM rakip birimlere 3 hasar ver. Birimler yok olursa 1 kart çek.",
            footer="ALAN: 3  •  EFSANEVİ",
            qty=1,
            color="#D46B27",
        ),
    ]


def _pick_col(row: dict[str, str], keys: tuple[str, ...]) -> str:
    lower_map = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k is not None}
    for k in keys:
        if k in lower_map and lower_map[k]:
            return lower_map[k]
    return ""


def load_cards_csv(csv_path: str) -> list[CardSpec]:
    """Load CardSpec list from UTF-8/Excel CSV (auto-detects ',' or ';' delimiter)."""
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except Exception:
            dialect = csv.excel
            if sample.count(";") > sample.count(","):
                dialect.delimiter = ";"
        reader = csv.DictReader(f, dialect=dialect)
        base_dir = os.path.dirname(os.path.abspath(csv_path))
        cards: list[CardSpec] = []
        for row in reader:
            name = _pick_col(row, ("ad", "isim", "name", "title", "kart"))
            if not name:
                continue
            ctype = _pick_col(row, ("tür", "tur", "type", "kategori", "category"))
            cost = _pick_col(row, ("maliyet", "cost", "mana", "bedel"))
            text = _pick_col(row, ("metin", "açıklama", "aciklama", "text", "effect", "description"))
            footer = _pick_col(row, ("altbilgi", "alt bilgi", "footer", "stats", "güç", "guc"))
            qty_raw = _pick_col(row, ("adet", "qty", "count", "miktar", "kopya"))
            try:
                qty = max(1, int(float(qty_raw))) if qty_raw else 1
            except Exception:
                qty = 1
            col_raw = _pick_col(row, ("renk", "color", "accent"))
            img_raw = _pick_col(row, ("görsel", "gorsel", "image", "art", "resim"))
            img_path = ""
            if img_raw:
                img_path = img_raw if os.path.isabs(img_raw) else os.path.join(base_dir, img_raw)
                if not os.path.isfile(img_path):
                    img_path = img_raw
            cards.append(
                CardSpec(
                    name=name,
                    card_type=ctype,
                    cost=cost,
                    text=text,
                    footer=footer,
                    qty=qty,
                    color=resolve_card_color(col_raw),
                    image_path=img_path,
                )
            )
    return cards


def save_cards_csv(cards: list[CardSpec], csv_path: str) -> None:
    """Save CardSpec list as UTF-8-SIG Excel-friendly CSV."""
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Ad", "Tür", "Maliyet", "Metin", "AltBilgi", "Adet", "Renk", "Görsel"])
        for c in cards:
            writer.writerow([c.name, c.card_type, c.cost, c.text, c.footer, c.qty, c.color, c.image_path])


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    """Word-wrap multiline text neatly within max_w pixels."""
    lines: list[str] = []
    for para in (text or "").replace("\\n", "\n").splitlines():
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            test = f"{cur} {w}"
            bbox = draw.textbbox((0, 0), test, font=font)
            if (bbox[2] - bbox[0]) <= max_w:
                cur = test
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def render_prototype_card(card: CardSpec, cfg: PrototypeConfig, scale_override: Optional[float] = None) -> Image.Image:
    """Render one crisp prototype card into an RGB PIL Image at target DPI (or preview scale)."""
    w_mm, h_mm = PROTO_CARD_SIZES_MM.get(cfg.size_name, (63.5, 88.9))
    dpi = max(72, min(600, int(cfg.dpi)))
    px_per_mm = scale_override if scale_override is not None else (dpi / 25.4)
    W = max(120, int(round(w_mm * px_per_mm)))
    H = max(160, int(round(h_mm * px_per_mm)))

    accent = hex_to_rgb(resolve_card_color(card.color))
    accent_dark = tuple(max(0, int(c * 0.62)) for c in accent)
    accent_soft = tuple(min(255, int(c * 0.18 + 255 * 0.82)) for c in accent)

    mode = cfg.theme_mode
    if mode == "minimal":
        bg_outer = (255, 255, 255)
        frame_fill = (255, 255, 255)
        header_fill = (250, 251, 253)
        header_fg = (20, 24, 34)
        body_fill = (255, 255, 255)
        body_fg = (28, 32, 42)
        type_fill = (242, 244, 248)
        type_fg = accent_dark
        border_col = accent
    elif mode == "dark":
        bg_outer = (18, 20, 26)
        frame_fill = (26, 29, 38)
        header_fill = accent_dark
        header_fg = (248, 250, 255)
        body_fill = (32, 35, 46)
        body_fg = (232, 236, 244)
        type_fill = (22, 24, 32)
        type_fg = tuple(min(255, int(c * 0.65 + 90)) for c in accent)
        border_col = accent
    else:
        # classic TCG
        bg_outer = (22, 24, 30)
        frame_fill = accent_soft
        header_fill = accent
        header_fg = (255, 255, 255)
        body_fill = (252, 252, 254)
        body_fg = (24, 28, 38)
        type_fill = accent_dark
        type_fg = (255, 255, 255)
        border_col = accent_dark

    im = Image.new("RGB", (W, H), bg_outer)
    d = ImageDraw.Draw(im)

    pad = max(6, int(round(W * 0.048)))
    inner_r = max(6, int(round(W * 0.028)))
    bw = max(2, int(round(W * 0.008)))

    # Outer card body panel
    ix0, iy0, ix1, iy1 = pad, pad, W - pad, H - pad
    d.rounded_rectangle([ix0, iy0, ix1, iy1], radius=inner_r, fill=frame_fill, outline=border_col, width=bw)

    in_pad = max(6, int(round(W * 0.032)))
    cx0, cx1 = ix0 + in_pad, ix1 - in_pad
    cw = cx1 - cx0

    # 1. Header Bar (Title + Cost Circle)
    hdr_h = max(22, int(round(H * 0.095)))
    hy0 = iy0 + in_pad
    hy1 = hy0 + hdr_h
    d.rounded_rectangle([cx0, hy0, cx1, hy1], radius=max(4, inner_r // 2), fill=header_fill, outline=border_col, width=max(1, bw // 2))

    # Cost badge on right of header if provided
    cost_r = 0
    if card.cost.strip():
        cost_r = int(round(hdr_h * 0.44))
        ccx = cx1 - cost_r - max(4, int(round(W * 0.015)))
        ccy = (hy0 + hy1) // 2
        d.ellipse([ccx - cost_r, ccy - cost_r, ccx + cost_r, ccy + cost_r], fill=(248, 250, 255), outline=accent_dark, width=max(2, bw))
        f_cost = load_truetype_font(max(11, int(round(hdr_h * 0.56))), bold=True)
        cb = d.textbbox((0, 0), card.cost.strip(), font=f_cost)
        d.text((ccx - (cb[2] - cb[0]) / 2 - cb[0], ccy - (cb[3] - cb[1]) / 2 - cb[1]), card.cost.strip(), fill=(18, 22, 32), font=f_cost)

    title_max_w = cw - (cost_r * 2 + 16 if cost_r else 12) - 10
    title_sz = max(12, int(round(hdr_h * 0.52)))
    f_title = load_truetype_font(title_sz, bold=True)
    # Shrink title gently if super long
    while title_sz > 10:
        tb = d.textbbox((0, 0), card.name, font=f_title)
        if (tb[2] - tb[0]) <= title_max_w:
            break
        title_sz -= 2
        f_title = load_truetype_font(title_sz, bold=True)
    tb = d.textbbox((0, 0), card.name, font=f_title)
    d.text((cx0 + max(8, int(W * 0.025)), (hy0 + hy1 - (tb[3] - tb[1])) / 2 - tb[1]), card.name, fill=header_fg, font=f_title)

    # 2. Artwork Frame
    gap = max(4, int(round(H * 0.016)))
    ay0 = hy1 + gap
    has_art = bool(card.image_path and os.path.isfile(card.image_path))
    art_h = int(round(H * (0.37 if (has_art or cfg.show_art_placeholder) else 0.0)))
    ay1 = ay0 + art_h
    if art_h > 10:
        if has_art:
            try:
                with Image.open(card.image_path) as raw:
                    art_im = fit_image_to_rect(ImageOps.exif_transpose(raw).convert("RGB"), cw, art_h, mode="cover")
                im.paste(art_im, (cx0, ay0))
            except Exception:
                has_art = False
        if not has_art:
            art_bg = (242, 245, 250) if mode != "dark" else (20, 23, 30)
            d.rectangle([cx0, ay0, cx1, ay1], fill=art_bg)
            # Subtle decorative diamond emblem
            mx, my = (cx0 + cx1) // 2, (ay0 + ay1) // 2
            dr = min(cw, art_h) // 4
            em_col = tuple(min(255, int(c * 0.35 + art_bg[i] * 0.65)) for i, c in enumerate(accent))
            d.polygon([(mx, my - dr), (mx + dr, my), (mx, my + dr), (mx - dr, my)], fill=em_col)
            d.ellipse([mx - dr // 2, my - dr // 2, mx + dr // 2, my + dr // 2], outline=accent, width=max(1, bw))
        d.rectangle([cx0, ay0, cx1, ay1], outline=border_col, width=max(1, bw // 2))

    # 3. Type Strip
    ty0 = (ay1 + gap) if art_h > 10 else ay0
    type_h = max(16, int(round(H * 0.062))) if card.card_type.strip() else 0
    ty1 = ty0 + type_h
    if type_h > 0:
        d.rounded_rectangle([cx0, ty0, cx1, ty1], radius=max(3, inner_r // 3), fill=type_fill)
        f_type = load_truetype_font(max(9, int(round(type_h * 0.54))), bold=True)
        tpb = d.textbbox((0, 0), card.card_type.strip(), font=f_type)
        d.text((cx0 + max(8, int(W * 0.024)), (ty0 + ty1 - (tpb[3] - tpb[1])) / 2 - tpb[1]), card.card_type.strip(), fill=type_fg, font=f_type)

    # 4. Footer Stats Bar (pinned to bottom)
    foot_h = max(18, int(round(H * 0.072))) if card.footer.strip() else 0
    fy1 = iy1 - in_pad
    fy0 = fy1 - foot_h
    if foot_h > 0:
        d.rounded_rectangle([cx0, fy0, cx1, fy1], radius=max(4, inner_r // 2), fill=header_fill, outline=border_col, width=max(1, bw // 2))
        f_foot = load_truetype_font(max(9, int(round(foot_h * 0.52))), bold=True)
        fb = d.textbbox((0, 0), card.footer.strip(), font=f_foot)
        d.text(((cx0 + cx1 - (fb[2] - fb[0])) / 2 - fb[0], (fy0 + fy1 - (fb[3] - fb[1])) / 2 - fb[1]), card.footer.strip(), fill=header_fg, font=f_foot)

    # 5. Description Text Box (fills remaining middle space cleanly)
    by0 = (ty1 + gap) if type_h > 0 else ty0
    by1 = (fy0 - gap) if foot_h > 0 else fy1
    if by1 - by0 > 24:
        d.rounded_rectangle([cx0, by0, cx1, by1], radius=max(4, inner_r // 2), fill=body_fill, outline=border_col, width=max(1, bw // 2))
        txt_pad = max(8, int(round(W * 0.035)))
        max_tw = max(40, cw - 2 * txt_pad)
        max_th = max(20, (by1 - by0) - 2 * txt_pad)

        body_sz = max(11, int(round(H * 0.038)))
        f_body = load_truetype_font(body_sz, bold=False)
        lines = _wrap_text(d, card.text, f_body, max_tw)
        line_h = int(round(body_sz * 1.32))
        while body_sz > 9 and len(lines) * line_h > max_th:
            body_sz -= 2
            f_body = load_truetype_font(body_sz, bold=False)
            lines = _wrap_text(d, card.text, f_body, max_tw)
            line_h = int(round(body_sz * 1.32))

        total_th = len(lines) * line_h
        cur_y = by0 + txt_pad + max(0, (max_th - total_th) // 3)
        for ln in lines:
            if cur_y + line_h > by1 - txt_pad // 2:
                break
            d.text((cx0 + txt_pad, cur_y), ln, fill=body_fg, font=f_body)
            cur_y += line_h

    return im


def export_prototype_cards(
    cards: list[CardSpec],
    output_dir: str,
    cfg: PrototypeConfig,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> tuple[list[str], str, str]:
    """Batch-render all prototype cards in parallel to PNGs + write Proxy decklist.txt.

    Returns (saved_png_paths, decklist_txt_path, decklist_text_content).
    """
    if not cards:
        raise ValueError("Üretilecek kart bulunamadı.")
    os.makedirs(output_dir, exist_ok=True)

    # Deduplicate safe file stems
    used: dict[str, int] = {}
    stems: list[str] = []
    for i, c in enumerate(cards, start=1):
        base = sanitize_filename(c.name) or f"card_{i:03d}"
        low = base.lower()
        if low in used:
            used[low] += 1
            stem = f"{base}_{used[low]}"
        else:
            used[low] = 1
            stem = base
        stems.append(stem)

    def _job(idx: int) -> str:
        im = render_prototype_card(cards[idx], cfg)
        out_p = os.path.join(output_dir, f"{stems[idx]}.png")
        im.save(out_p, format="PNG")
        return out_p

    saved: dict[int, str] = {}
    total = len(cards)
    done = 0
    workers = min(8, max(2, os.cpu_count() or 4))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_job, i): i for i in range(total)}
        for fut in as_completed(futs):
            i = futs[fut]
            saved[i] = fut.result()
            done += 1
            if on_progress:
                on_progress(done, total)

    ordered = [saved[i] for i in range(total)]
    deck_lines = [f"{max(1, int(cards[i].qty))} {stems[i]}" for i in range(total)]
    deck_txt = "\n".join(deck_lines)
    deck_path = os.path.join(output_dir, "decklist.txt")
    with open(deck_path, "w", encoding="utf-8") as f:
        f.write(deck_txt + "\n")

    return ordered, deck_path, deck_txt
