"""PDF Card & Embedded Image Extraction Engine.

Supports two workflows:
1. Lossless Embedded Image Ripper (pypdf): extracts native embedded images directly from a PDF
   with SHA-1 deduplication and usage count tracking (e.g. card_001_x4.png).
2. High-DPI PDF Grid Card Ripper (pypdfium2 + sheet_splitter): renders PDF pages at 150-600 DPI
   and slices cards using uniform or user-adjusted fractional cut lines across selected pages.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import hashlib
import io
import os
from typing import Callable, Optional

from PIL import Image
from pypdf import PdfReader
import pypdfium2 as pdfium

from engine.sheet_splitter import (
    EXPORT_FORMATS,
    SplitConfig,
    compute_cell_boxes,
    detect_empty_cells,
    sanitize_filename,
)


@dataclass
class ExtractedImageItem:
    uid: str
    index: int
    width: int
    height: int
    ext: str                  # e.g. '.jpg', '.png'
    usage_count: int
    first_page: int           # 1-based page number
    raw_bytes: bytes
    preview_pil: Image.Image  # downscaled <= 240px RGB preview for fast gallery UI
    selected: bool = True
    source_name: str = ""     # basename of originating PDF (shown in multi-PDF mode)
    custom_name: str = ""     # optional per-card filename stem overriding prefix+order


@dataclass
class GridRipResult:
    saved_count: int = 0
    skipped_count: int = 0
    output_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def parse_page_selection(mode: str, custom_expr: str, total_pages: int) -> list[int]:
    """Return sorted 0-based page indices for mode in ('all', 'odd', 'even', 'custom')."""
    if total_pages <= 0:
        return []
    m = mode.lower().strip()
    if m == "all":
        return list(range(total_pages))
    if m == "odd":
        return [i for i in range(total_pages) if (i + 1) % 2 == 1]
    if m == "even":
        return [i for i in range(total_pages) if (i + 1) % 2 == 0]

    indices: list[int] = []
    seen: set[int] = set()
    for part in custom_expr.replace(";", ",").split(","):
        tok = part.strip()
        if not tok:
            continue
        if "-" in tok:
            bounds = tok.split("-", 1)
            try:
                a = max(1, int(bounds[0].strip()))
                b = min(total_pages, int(bounds[1].strip()))
                if a > b:
                    a, b = b, a
                for p in range(a, b + 1):
                    if p - 1 not in seen:
                        seen.add(p - 1)
                        indices.append(p - 1)
            except ValueError:
                continue
        else:
            try:
                p = int(tok)
                if 1 <= p <= total_pages and (p - 1) not in seen:
                    seen.add(p - 1)
                    indices.append(p - 1)
            except ValueError:
                continue
    return indices


def get_pdf_page_info(pdf_path: str) -> tuple[int, list[tuple[float, float]]]:
    """Return (page_count, [(width_mm, height_mm), ...]) using PDFium without rendering pixels."""
    doc = pdfium.PdfDocument(pdf_path)
    try:
        n = len(doc)
        sizes: list[tuple[float, float]] = []
        for i in range(n):
            w_pt, h_pt = doc.get_page_size(i)
            sizes.append((round(w_pt * 25.4 / 72.0, 1), round(h_pt * 25.4 / 72.0, 1)))
        return n, sizes
    finally:
        doc.close()


def render_pdf_page(pdf_path: str, page_idx: int, dpi: int = 150) -> Image.Image:
    """Render a single 0-based PDF page to an RGB PIL Image at the requested DPI."""
    doc = pdfium.PdfDocument(pdf_path)
    try:
        idx = max(0, min(len(doc) - 1, int(page_idx)))
        page = doc[idx]
        try:
            bmp = page.render(scale=float(dpi) / 72.0)
            pil_img = bmp.to_pil().convert("RGB")
            bmp.close()
            return pil_img
        finally:
            page.close()
    finally:
        doc.close()


# ── Mode A: Lossless Embedded Image Extraction ───────────────────────────────
def scan_embedded_images(
    pdf_path: str,
    page_indices: Optional[list[int]] = None,
    min_dim_px: int = 64,
    deduplicate: bool = True,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> list[ExtractedImageItem]:
    """Extract embedded images from PDF pages with deduplication and usage counting."""
    reader = PdfReader(pdf_path)
    total_pages = len(reader.pages)
    target_pages = page_indices if page_indices is not None else list(range(total_pages))

    by_hash: dict[str, ExtractedImageItem] = {}
    items: list[ExtractedImageItem] = []
    src_name = os.path.basename(pdf_path)

    for step, p_idx in enumerate(target_pages, start=1):
        if not (0 <= p_idx < total_pages):
            continue
        page = reader.pages[p_idx]
        try:
            page_images = list(page.images)
        except Exception:
            page_images = []

        for img_file in page_images:
            try:
                raw = img_file.data
                if not raw:
                    continue
                digest = hashlib.sha1(raw).hexdigest()
                if deduplicate and digest in by_hash:
                    by_hash[digest].usage_count += 1
                    continue

                with Image.open(io.BytesIO(raw)) as pil:
                    w, h = pil.size
                    if w < min_dim_px or h < min_dim_px:
                        continue
                    prev = pil.convert("RGB")
                    prev.thumbnail((220, 220), Image.LANCZOS)

                _, ext = os.path.splitext(img_file.name or "")
                ext = ext.lower() if ext else ".png"
                if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
                    ext = ".png"

                item = ExtractedImageItem(
                    uid=f"{digest[:10]}_{len(items)}",
                    index=len(items) + 1,
                    width=w,
                    height=h,
                    ext=ext,
                    usage_count=1,
                    first_page=p_idx + 1,
                    raw_bytes=raw,
                    preview_pil=prev,
                    selected=True,
                    source_name=src_name,
                )
                items.append(item)
                if deduplicate:
                    by_hash[digest] = item
            except Exception:
                continue

        if on_progress:
            on_progress(step, max(1, len(target_pages)))

    return items


def scan_embedded_images_multi(
    pdf_paths: list[str],
    page_mode: str = "all",
    custom_expr: str = "",
    min_dim_px: int = 64,
    deduplicate: bool = True,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> list[ExtractedImageItem]:
    """Extract embedded images across multiple PDFs with cross-file deduplication & usage counting."""
    valid_paths = [p for p in pdf_paths if p and os.path.isfile(p)]
    if not valid_paths:
        return []

    work_plan: list[tuple[str, PdfReader, list[int]]] = []
    total_pages_all = 0
    for path in valid_paths:
        reader = PdfReader(path)
        pages = parse_page_selection(page_mode, custom_expr, len(reader.pages))
        work_plan.append((path, reader, pages))
        total_pages_all += len(pages)

    total_steps = max(1, total_pages_all)
    done_steps = 0
    by_hash: dict[str, ExtractedImageItem] = {}
    items: list[ExtractedImageItem] = []

    for path, reader, target_pages in work_plan:
        src_name = os.path.basename(path)
        total_pages = len(reader.pages)
        for p_idx in target_pages:
            if 0 <= p_idx < total_pages:
                page = reader.pages[p_idx]
                try:
                    page_images = list(page.images)
                except Exception:
                    page_images = []

                for img_file in page_images:
                    try:
                        raw = img_file.data
                        if not raw:
                            continue
                        digest = hashlib.sha1(raw).hexdigest()
                        if deduplicate and digest in by_hash:
                            by_hash[digest].usage_count += 1
                            continue

                        with Image.open(io.BytesIO(raw)) as pil:
                            w, h = pil.size
                            if w < min_dim_px or h < min_dim_px:
                                continue
                            prev = pil.convert("RGB")
                            prev.thumbnail((220, 220), Image.LANCZOS)

                        _, ext = os.path.splitext(img_file.name or "")
                        ext = ext.lower() if ext else ".png"
                        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
                            ext = ".png"

                        item = ExtractedImageItem(
                            uid=f"{digest[:10]}_{len(items)}",
                            index=len(items) + 1,
                            width=w,
                            height=h,
                            ext=ext,
                            usage_count=1,
                            first_page=p_idx + 1,
                            raw_bytes=raw,
                            preview_pil=prev,
                            selected=True,
                            source_name=src_name,
                        )
                        items.append(item)
                        if deduplicate:
                            by_hash[digest] = item
                    except Exception:
                        continue

            done_steps += 1
            if on_progress:
                on_progress(done_steps, total_steps)

    return items


def save_embedded_images(
    items: list[ExtractedImageItem],
    output_dir: str,
    format_mode: str = "SOURCE",    # 'SOURCE' | 'PNG' | 'JPG' | 'WEBP'
    add_count_suffix: bool = True,
    prefix: str = "card_",
    quality: int = 92,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> list[str]:
    """Save selected ExtractedImageItems to output_dir in exact gallery order.

    Items with a non-empty ``custom_name`` use that sanitized name; unnamed items use
    ``<prefix><seq>`` following the exact sequence of ``items`` (after any drag-reordering).
    """
    os.makedirs(output_dir, exist_ok=True)
    active = [it for it in items if it.selected]
    if not active:
        return []

    digits = max(3, len(str(len(active))))
    fmt_upper = format_mode.upper()
    clean_prefix = sanitize_filename(prefix)

    # Pre-compute deterministic, collision-free paths in exact reordered sequence
    used_names: dict[str, int] = {}
    save_plan: list[tuple[int, ExtractedImageItem, str, str]] = []
    for seq, it in enumerate(active, start=1):
        suffix = f"_x{it.usage_count}" if (add_count_suffix and it.usage_count > 1) else ""
        raw_custom = (it.custom_name or "").strip()
        clean_custom = sanitize_filename(raw_custom) if raw_custom else ""
        if clean_custom:
            base_stem = f"{clean_custom}{suffix}"
        else:
            num = str(seq).zfill(digits)
            base_stem = f"{clean_prefix}{num}{suffix}"

        if fmt_upper == "SOURCE":
            pil_fmt, ext = "SOURCE", it.ext
        else:
            pil_fmt, ext = EXPORT_FORMATS.get(fmt_upper, ("PNG", ".png"))

        key = f"{base_stem}{ext}".lower()
        if key in used_names:
            used_names[key] += 1
            final_stem = f"{base_stem}_{used_names[key]}"
        else:
            used_names[key] = 1
            final_stem = base_stem

        out_path = os.path.join(output_dir, f"{final_stem}{ext}")
        save_plan.append((seq, it, out_path, pil_fmt))

    def _save_one(it: ExtractedImageItem, out_path: str, pil_fmt: str) -> str:
        if pil_fmt == "SOURCE":
            with open(out_path, "wb") as f:
                f.write(it.raw_bytes)
            return out_path

        with Image.open(io.BytesIO(it.raw_bytes)) as im:
            if pil_fmt in ("JPEG", "BMP") and im.mode != "RGB":
                im = im.convert("RGB")
            kw = {"quality": quality, "subsampling": 0} if pil_fmt == "JPEG" else ({"quality": quality} if pil_fmt == "WEBP" else {})
            im.save(out_path, format=pil_fmt, **kw)
        return out_path

    saved: dict[int, str] = {}
    workers = min(8, max(2, os.cpu_count() or 4))
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_save_one, it, out_path, pil_fmt): seq for seq, it, out_path, pil_fmt in save_plan}
        for fut in as_completed(futs):
            seq = futs[fut]
            saved[seq] = fut.result()
            done += 1
            if on_progress:
                on_progress(done, len(save_plan))

    return [saved[i] for i in sorted(saved.keys())]


# ── Mode B: High-DPI PDF Grid Card Ripper ────────────────────────────────────
def export_pdf_grid_cards(
    pdf_path: str,
    page_indices: list[int],
    output_dir: str,
    dpi: int,
    rows: int,
    cols: int,
    x_fracs: list[float],          # length cols + 1, values in [0.0..1.0]
    y_fracs: list[float],          # length rows + 1, values in [0.0..1.0]
    trim_x_frac: float = 0.0,
    trim_y_frac: float = 0.0,
    output_format: str = "PNG",
    quality: int = 92,
    prefix: str = "",
    auto_skip_empty: bool = True,
    skipped_slots: Optional[set[int]] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    start_seq: int = 1,
) -> GridRipResult:
    """Render each selected PDF page at target DPI and slice cards using fractional cut lines."""
    os.makedirs(output_dir, exist_ok=True)
    pil_fmt, ext = EXPORT_FORMATS.get(output_format.upper(), ("PNG", ".png"))
    clean_prefix = sanitize_filename(prefix)
    manual_skip = skipped_slots or set()

    result = GridRipResult()
    if not page_indices:
        return result

    doc = pdfium.PdfDocument(pdf_path)
    seq_num = max(1, int(start_seq))
    try:
        total_pages = len(page_indices)
        for p_step, p_idx in enumerate(page_indices, start=1):
            if not (0 <= p_idx < len(doc)):
                continue
            if on_progress:
                on_progress(p_step - 1, total_pages, f"Sayfa {p_idx + 1} render ediliyor ({dpi} DPI)...")

            page = doc[p_idx]
            try:
                bmp = page.render(scale=float(dpi) / 72.0)
                img = bmp.to_pil().convert("RGB")
                bmp.close()
            finally:
                page.close()

            w, h = img.size
            x_cuts = [max(0, min(w, int(round(f * w)))) for f in x_fracs]
            y_cuts = [max(0, min(h, int(round(f * h)))) for f in y_fracs]
            tx = max(0, int(round(trim_x_frac * w)))
            ty = max(0, int(round(trim_y_frac * h)))

            cfg = SplitConfig(
                rows=rows,
                cols=cols,
                trim_x=tx,
                trim_y=ty,
                output_format=output_format,
                quality=quality,
                custom_x_cuts=x_cuts,
                custom_y_cuts=y_cuts,
            )
            boxes = compute_cell_boxes(w, h, cfg)
            empties = detect_empty_cells(img, cfg) if auto_skip_empty else set()
            skip_set = manual_skip | empties

            for box in boxes:
                if box.index in skip_set:
                    result.skipped_count += 1
                    continue
                crop = img.crop(box.crop_rect)
                stem = f"{clean_prefix}{seq_num}" if clean_prefix else str(seq_num)
                out_path = os.path.join(output_dir, f"{stem}{ext}")
                kw = {"quality": quality, "subsampling": 0} if pil_fmt == "JPEG" else ({"quality": quality} if pil_fmt == "WEBP" else {})
                crop.save(out_path, format=pil_fmt, **kw)
                result.output_files.append(out_path)
                result.saved_count += 1
                seq_num += 1

            if on_progress:
                on_progress(p_step, total_pages, f"Sayfa {p_idx + 1} kesildi ({result.saved_count} kart)")
    except Exception as e:
        result.errors.append(str(e))
    finally:
        doc.close()

    return result


def export_pdf_grid_cards_multi(
    pdf_paths: list[str],
    page_mode: str,
    custom_expr: str,
    output_dir: str,
    dpi: int,
    rows: int,
    cols: int,
    x_fracs: list[float],
    y_fracs: list[float],
    trim_x_frac: float = 0.0,
    trim_y_frac: float = 0.0,
    output_format: str = "PNG",
    quality: int = 92,
    prefix: str = "",
    auto_skip_empty: bool = True,
    skipped_slots: Optional[set[int]] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> GridRipResult:
    """Batch-slice card grids across multiple PDFs with continuous non-colliding numbering."""
    valid_paths = [p for p in pdf_paths if p and os.path.isfile(p)]
    agg = GridRipResult()
    if not valid_paths:
        return agg

    plan: list[tuple[str, list[int]]] = []
    total_pages_all = 0
    for p in valid_paths:
        cnt, _ = get_pdf_page_info(p)
        pages = parse_page_selection(page_mode, custom_expr, cnt)
        plan.append((p, pages))
        total_pages_all += len(pages)

    total_steps = max(1, total_pages_all)
    completed_pages = 0
    next_seq = 1
    n_files = len(plan)

    for f_idx, (pdf_path, pages) in enumerate(plan, start=1):
        fname = os.path.basename(pdf_path)
        if not pages:
            continue

        def _file_progress(d: int, _t: int, msg: str, base=completed_pages, fi=f_idx, fn=fname) -> None:
            if on_progress:
                tag = f"[{fi}/{n_files}] {fn} — " if n_files > 1 else ""
                on_progress(base + d, total_steps, f"{tag}{msg}")

        res = export_pdf_grid_cards(
            pdf_path,
            pages,
            output_dir,
            dpi=dpi,
            rows=rows,
            cols=cols,
            x_fracs=x_fracs,
            y_fracs=y_fracs,
            trim_x_frac=trim_x_frac,
            trim_y_frac=trim_y_frac,
            output_format=output_format,
            quality=quality,
            prefix=prefix,
            auto_skip_empty=auto_skip_empty,
            skipped_slots=skipped_slots,
            on_progress=_file_progress,
            start_seq=next_seq,
        )
        agg.saved_count += res.saved_count
        agg.skipped_count += res.skipped_count
        agg.output_files.extend(res.output_files)
        agg.errors.extend(res.errors)
        next_seq += res.saved_count
        completed_pages += len(pages)

    return agg
