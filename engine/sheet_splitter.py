"""High-speed TTS Raw Sprite / Deck Sheet splitting engine.

Supports:
- Floating-point accurate grid slicing (no cumulative pixel drift)
- Outer margin masking (top/bottom/left/right px) + per-cell inner trim (x/y px)
- Fast empty/uniform cell auto-detection (handles solid black, white, or transparent slots)
- Per-cell custom naming, prefix/suffix, zero-padding, TTS 70th-slot card_back convention
- Multi-threaded parallel file export via ThreadPoolExecutor
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import os
import re
from typing import Callable, Optional

from PIL import Image, ImageStat


TTS_GRID_PRESETS: list[tuple[str, int, int]] = [
    ("TTS 10×7 (70)", 7, 10),
    ("TTS 10×5 (50)", 5, 10),
    ("5×4 (20)",      4, 5),
    ("4×4 (16)",      4, 4),
    ("3×3 (9)",       3, 3),
]

EXPORT_FORMATS: dict[str, tuple[str, str]] = {
    "PNG":  ("PNG",  ".png"),
    "JPG":  ("JPEG", ".jpg"),
    "WEBP": ("WEBP", ".webp"),
    "BMP":  ("BMP",  ".bmp"),
}

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass
class SplitConfig:
    rows: int = 7
    cols: int = 10
    margin_top: int = 0
    margin_bottom: int = 0
    margin_left: int = 0
    margin_right: int = 0
    trim_x: int = 0
    trim_y: int = 0
    output_format: str = "PNG"     # 'PNG' | 'JPG' | 'WEBP' | 'BMP'
    quality: int = 92
    prefix: str = ""
    suffix: str = ""
    start_index: int = 1
    zero_pad: bool = False
    last_is_card_back: bool = False
    # Optional manual pixel cut positions (lengths cols+1 and rows+1)
    custom_x_cuts: Optional[list[int]] = None
    custom_y_cuts: Optional[list[int]] = None


@dataclass
class CellBox:
    index: int                     # 0-based left-to-right, top-to-bottom
    row: int
    col: int
    raw_rect: tuple[int, int, int, int]    # (x0, y0, x1, y1) full grid cell
    crop_rect: tuple[int, int, int, int]   # (x0, y0, x1, y1) after inner trim


@dataclass
class SplitResult:
    saved_count: int = 0
    skipped_count: int = 0
    output_files: list[str] = field(default_factory=list)
    card_back_file: Optional[str] = None
    errors: list[str] = field(default_factory=list)


def sanitize_filename(name: str) -> str:
    cleaned = _INVALID_FILENAME_RE.sub("_", name.strip()).strip(". ")
    return cleaned


def compute_uniform_cuts(img_w: int, img_h: int, cfg: SplitConfig) -> tuple[list[int], list[int]]:
    """Return evenly spaced integer pixel cut lines (x_cuts[cols+1], y_cuts[rows+1])."""
    rows = max(1, int(cfg.rows))
    cols = max(1, int(cfg.cols))
    ml = max(0, min(img_w - 1, int(cfg.margin_left)))
    mr = max(0, min(img_w - 1 - ml, int(cfg.margin_right)))
    mt = max(0, min(img_h - 1, int(cfg.margin_top)))
    mb = max(0, min(img_h - 1 - mt, int(cfg.margin_bottom)))

    eff_w = max(1, img_w - ml - mr)
    eff_h = max(1, img_h - mt - mb)
    cell_w = eff_w / cols
    cell_h = eff_h / rows

    x_cuts = [int(round(ml + c * cell_w)) for c in range(cols + 1)]
    y_cuts = [int(round(mt + r * cell_h)) for r in range(rows + 1)]
    return x_cuts, y_cuts


def compute_cell_boxes(img_w: int, img_h: int, cfg: SplitConfig) -> list[CellBox]:
    """Compute exact integer pixel bounding boxes for every grid cell (left->right, top->bottom)."""
    rows = max(1, int(cfg.rows))
    cols = max(1, int(cfg.cols))
    ux, uy = compute_uniform_cuts(img_w, img_h, cfg)

    if cfg.custom_x_cuts is not None and len(cfg.custom_x_cuts) == cols + 1:
        x_cuts = [max(0, min(img_w, int(v))) for v in cfg.custom_x_cuts]
    else:
        x_cuts = ux

    if cfg.custom_y_cuts is not None and len(cfg.custom_y_cuts) == rows + 1:
        y_cuts = [max(0, min(img_h, int(v))) for v in cfg.custom_y_cuts]
    else:
        y_cuts = uy

    tx = max(0, int(cfg.trim_x))
    ty = max(0, int(cfg.trim_y))

    boxes: list[CellBox] = []
    idx = 0
    for r in range(rows):
        y0 = y_cuts[r]
        y1 = max(y0 + 1, y_cuts[r + 1])
        for c in range(cols):
            x0 = x_cuts[c]
            x1 = max(x0 + 1, x_cuts[c + 1])

            cx0 = min(x1 - 1, x0 + tx)
            cy0 = min(y1 - 1, y0 + ty)
            cx1 = max(cx0 + 1, x1 - tx)
            cy1 = max(cy0 + 1, y1 - ty)

            boxes.append(
                CellBox(
                    index=idx,
                    row=r,
                    col=c,
                    raw_rect=(x0, y0, x1, y1),
                    crop_rect=(cx0, cy0, cx1, cy1),
                )
            )
            idx += 1
    return boxes


def detect_empty_cells(
    img: Image.Image,
    cfg: SplitConfig,
    stddev_threshold: float = 4.5,
) -> set[int]:
    """Fast detection of uniform/empty cells (solid black, solid white, or transparent slots).

    Operates on a downscaled copy for instant (<50ms) feedback even on 8000x8000 raw sheets.
    """
    orig_w, orig_h = img.size
    scale = min(1.0, 1200.0 / max(1, orig_w, orig_h))
    if scale < 1.0:
        sw = max(1, int(round(orig_w * scale)))
        sh = max(1, int(round(orig_h * scale)))
        work = img.resize((sw, sh), Image.BILINEAR)
    else:
        work = img

    has_alpha = work.mode in ("RGBA", "LA")
    boxes = compute_cell_boxes(orig_w, orig_h, cfg)
    empty_indices: set[int] = set()

    for box in boxes:
        x0, y0, x1, y1 = box.crop_rect
        sx0 = max(0, int(round(x0 * scale)))
        sy0 = max(0, int(round(y0 * scale)))
        sx1 = min(work.width, max(sx0 + 1, int(round(x1 * scale))))
        sy1 = min(work.height, max(sy0 + 1, int(round(y1 * scale))))

        # Inset 6% to ignore faint 1px cell border bleed
        pad_x = max(0, int((sx1 - sx0) * 0.06))
        pad_y = max(0, int((sy1 - sy0) * 0.06))
        if sx1 - sx0 > 2 * pad_x + 2 and sy1 - sy0 > 2 * pad_y + 2:
            sx0 += pad_x
            sx1 -= pad_x
            sy0 += pad_y
            sy1 -= pad_y

        crop = work.crop((sx0, sy0, sx1, sy1))
        if has_alpha:
            alpha_stat = ImageStat.Stat(crop.getchannel("A"))
            if alpha_stat.mean[0] < 8.0:
                empty_indices.add(box.index)
                continue

        rgb_crop = crop.convert("RGB")
        stat = ImageStat.Stat(rgb_crop)
        max_std = max(stat.stddev)
        if max_std <= stddev_threshold:
            empty_indices.add(box.index)

    return empty_indices


def resolve_cell_stems(
    total_cells: int,
    custom_names: dict[int, str],
    skipped: set[int],
    cfg: SplitConfig,
) -> dict[int, str]:
    """Resolve unique output filename stems (without extension) for all non-skipped cells."""
    digits = max(2, len(str(cfg.start_index + total_cells - 1))) if cfg.zero_pad else 1
    last_slot = total_cells - 1

    stems: dict[int, str] = {}
    used_lower: dict[str, int] = {}

    for idx in range(total_cells):
        if idx in skipped:
            continue

        custom = sanitize_filename(custom_names.get(idx, ""))
        if custom:
            base = custom
        elif cfg.last_is_card_back and idx == last_slot:
            base = "card_back"
        else:
            num = cfg.start_index + idx
            num_str = str(num).zfill(digits) if cfg.zero_pad else str(num)
            base = sanitize_filename(f"{cfg.prefix}{num_str}{cfg.suffix}") or str(num)

        key = base.lower()
        if key in used_lower:
            used_lower[key] += 1
            unique_name = f"{base}_{used_lower[key]}"
        else:
            used_lower[key] = 1
            unique_name = base
        stems[idx] = unique_name

    return stems


def export_split_cells(
    image_path: str,
    output_dir: str,
    cfg: SplitConfig,
    custom_names: dict[int, str],
    skipped: set[int],
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> SplitResult:
    """Slice and save all active grid cells in parallel threads."""
    os.makedirs(output_dir, exist_ok=True)
    pil_fmt, ext = EXPORT_FORMATS.get(cfg.output_format.upper(), ("PNG", ".png"))

    with Image.open(image_path) as src:
        src.load()
        img = src.copy()

    boxes = compute_cell_boxes(img.width, img.height, cfg)
    stems = resolve_cell_stems(len(boxes), custom_names, skipped, cfg)
    active_boxes = [b for b in boxes if b.index not in skipped]

    result = SplitResult(skipped_count=len(boxes) - len(active_boxes))
    total = len(active_boxes)
    if total == 0:
        return result

    last_slot = len(boxes) - 1
    quality = max(50, min(100, int(cfg.quality)))

    def _save_one(box: CellBox) -> tuple[int, str]:
        stem = stems[box.index]
        out_path = os.path.join(output_dir, f"{stem}{ext}")
        crop = img.crop(box.crop_rect)
        if pil_fmt in ("JPEG", "BMP") and crop.mode != "RGB":
            if crop.mode == "RGBA":
                bg = Image.new("RGB", crop.size, (255, 255, 255))
                bg.paste(crop, mask=crop.getchannel("A"))
                crop = bg
            else:
                crop = crop.convert("RGB")
        save_kw: dict = {}
        if pil_fmt == "JPEG":
            save_kw = {"quality": quality, "subsampling": 0}
        elif pil_fmt == "WEBP":
            save_kw = {"quality": quality, "method": 4}
        elif pil_fmt == "PNG":
            save_kw = {"compress_level": 6}
        crop.save(out_path, format=pil_fmt, **save_kw)
        return box.index, out_path

    workers = min(8, max(2, os.cpu_count() or 4))
    done = 0
    saved_map: dict[int, str] = {}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_save_one, box): box for box in active_boxes}
        for fut in as_completed(futures):
            box = futures[fut]
            try:
                idx, path = fut.result()
                saved_map[idx] = path
                if cfg.last_is_card_back and idx == last_slot and not custom_names.get(idx, "").strip():
                    result.card_back_file = path
            except Exception as e:
                result.errors.append(f"Hücre #{box.index + 1}: {e}")
            done += 1
            if on_progress:
                on_progress(done, total)

    result.output_files = [saved_map[b.index] for b in active_boxes if b.index in saved_map]
    result.saved_count = len(result.output_files)
    return result
