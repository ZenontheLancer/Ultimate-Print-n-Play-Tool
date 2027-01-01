"""High-performance image utilities: LRU preview cache, shared corner masks, bleed & transforms."""

from __future__ import annotations

from collections import OrderedDict
import os
import threading
from typing import Optional
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk


def rotate_image_cw(img: Image.Image, degrees_cw: int) -> Image.Image:
    """Losslessly rotate a PIL image clockwise by 0 / 90 / 180 / 270 degrees."""
    deg = int(degrees_cw) % 360
    if deg == 90:
        return img.transpose(Image.Transpose.ROTATE_270)
    if deg == 180:
        return img.transpose(Image.Transpose.ROTATE_180)
    if deg == 270:
        return img.transpose(Image.Transpose.ROTATE_90)
    return img


# ── Bounded LRU Thumbnail Cache (never stores full-res images in RAM!) ───────
class ThumbnailCache:
    """Thread-safe LRU cache holding downscaled RGB previews (max_dim px)."""

    def __init__(self, max_items: int = 450, max_dim: int = 380):
        self.max_items = max_items
        self.max_dim = max_dim
        self._lock = threading.Lock()
        self._pil_cache: OrderedDict[str, Image.Image] = OrderedDict()
        self._photo_cache: OrderedDict[tuple, ImageTk.PhotoImage] = OrderedDict()

    def get_preview(self, path: str) -> Image.Image:
        """Return a downscaled RGB PIL Image (at most max_dim on longest side)."""
        with self._lock:
            img = self._pil_cache.get(path)
            if img is not None:
                self._pil_cache.move_to_end(path)
                return img

        with Image.open(path) as raw:
            # draft() accelerates JPEG decoding drastically when downscaling
            if raw.format == "JPEG":
                try:
                    raw.draft("RGB", (self.max_dim * 2, self.max_dim * 2))
                except Exception:
                    pass
            im = raw.convert("RGB")
            if max(im.size) > self.max_dim:
                im.thumbnail((self.max_dim, self.max_dim), Image.LANCZOS)
            else:
                im = im.copy()

        with self._lock:
            self._pil_cache[path] = im
            self._pil_cache.move_to_end(path)
            while len(self._pil_cache) > self.max_items:
                self._pil_cache.popitem(last=False)
        return im

    def get_photo(
        self,
        path: str,
        target_w: int,
        target_h: int,
        rounded: bool = True,
        rotate_cw: int = 0,
    ) -> ImageTk.PhotoImage:
        """Return cached Tk PhotoImage for gallery tiles (must be called on main thread)."""
        deg = int(rotate_cw) % 360
        key = (path, target_w, target_h, rounded, deg)
        ph = self._photo_cache.get(key)
        if ph is not None:
            self._photo_cache.move_to_end(key)
            return ph

        base = self.get_preview(path)
        if deg:
            base = rotate_image_cw(base, deg)
        ratio = min(target_w / max(1, base.width), target_h / max(1, base.height))
        new_size = (max(1, int(base.width * ratio)), max(1, int(base.height * ratio)))
        thumb = base.resize(new_size, Image.LANCZOS)
        if rounded:
            thumb = soft_round(thumb, max(3, int(min(new_size) * 0.045)))
        ph = ImageTk.PhotoImage(thumb)
        self._photo_cache[key] = ph
        while len(self._photo_cache) > self.max_items * 2:
            self._photo_cache.popitem(last=False)
        return ph

    def clear_photos(self) -> None:
        self._photo_cache.clear()

    def clear_all(self) -> None:
        with self._lock:
            self._pil_cache.clear()
        self._photo_cache.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._pil_cache)


# ── Shared Corner-Mask Cache (massive speedup for high-DPI card PDFs) ────────
_CORNER_MASK_CACHE: OrderedDict[tuple, Image.Image] = OrderedDict()
_CORNER_MASK_LOCK = threading.Lock()


def _get_corner_mask(w_px: int, h_px: int, radius_px: float, ss: int = 2) -> Image.Image:
    """Cached inverted rounded-rect mask (255 on the 4 corner cutouts, 0 inside card)."""
    key = (w_px, h_px, round(radius_px, 2), ss)
    with _CORNER_MASK_LOCK:
        mask = _CORNER_MASK_CACHE.get(key)
        if mask is not None:
            _CORNER_MASK_CACHE.move_to_end(key)
            return mask

    # Cap supersampling on very large images to avoid multi-gigapixel temp masks
    eff_ss = 1 if (w_px * h_px > 4_000_000) else ss
    mw, mh = w_px * eff_ss, h_px * eff_ss
    m = Image.new("L", (mw, mh), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        [0, 0, mw - 1, mh - 1], radius=radius_px * eff_ss, fill=255
    )
    if eff_ss > 1:
        m = m.resize((w_px, h_px), Image.LANCZOS)
    corner_mask = ImageOps.invert(m)

    with _CORNER_MASK_LOCK:
        _CORNER_MASK_CACHE[key] = corner_mask
        while len(_CORNER_MASK_CACHE) > 24:
            _CORNER_MASK_CACHE.popitem(last=False)
    return corner_mask


def whiten_card_corners(
    img: Image.Image,
    offset_px: int,
    w_px: int,
    h_px: int,
    radius_px: float,
    ss: int = 2,
) -> Image.Image:
    """Whiten the 4 corners of the card area (inside bleed) using a shared cached mask."""
    radius_px = max(0.0, min(float(radius_px), w_px / 2, h_px / 2))
    if radius_px <= 0 or w_px < 2 or h_px < 2:
        return img
    img = img.convert("RGB")
    corner_mask = _get_corner_mask(w_px, h_px, radius_px, ss=ss)
    img.paste((255, 255, 255), (offset_px, offset_px, offset_px + w_px, offset_px + h_px), corner_mask)
    return img


def soft_round(img: Image.Image, radius: int, ss: int = 2) -> Image.Image:
    """Fast anti-aliased rounded corners for UI preview thumbnails."""
    img = img.convert("RGBA")
    w, h = img.size
    mask = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, w * ss - 1, h * ss - 1], radius=radius * ss, fill=255
    )
    img.putalpha(mask.resize((w, h), Image.LANCZOS))
    return img


def add_bleed(img: Image.Image, bleed_px: int, mode: str = "clone") -> Image.Image:
    """Extend card edges outward by bleed_px on all four sides.

    mode:
      - 'clone': stretches the outermost 1px edge outward (classic solid/simple border bleed)
      - 'mirror': reflects the nearest bleed_px pixels symmetrically across each edge (seamless on art/textures)
    """
    if bleed_px <= 0:
        return img
    img = img.convert("RGB")
    w, h = img.size
    if w <= 0 or h <= 0:
        return img
    new_w, new_h = w + 2 * bleed_px, h + 2 * bleed_px
    canvas = Image.new("RGB", (new_w, new_h))
    canvas.paste(img, (bleed_px, bleed_px))

    if mode == "mirror":
        bw = min(bleed_px, w)
        left_strip = ImageOps.mirror(img.crop((0, 0, bw, h)))
        right_strip = ImageOps.mirror(img.crop((w - bw, 0, w, h)))
        if bw < bleed_px:
            left_strip = left_strip.resize((bleed_px, h), Image.BILINEAR)
            right_strip = right_strip.resize((bleed_px, h), Image.BILINEAR)
        canvas.paste(left_strip, (0, bleed_px))
        canvas.paste(right_strip, (bleed_px + w, bleed_px))

        bh = min(bleed_px, h)
        top_strip = ImageOps.flip(canvas.crop((0, bleed_px, new_w, bleed_px + bh)))
        bot_strip = ImageOps.flip(canvas.crop((0, bleed_px + h - bh, new_w, bleed_px + h)))
        if bh < bleed_px:
            top_strip = top_strip.resize((new_w, bleed_px), Image.BILINEAR)
            bot_strip = bot_strip.resize((new_w, bleed_px), Image.BILINEAR)
        canvas.paste(top_strip, (0, 0))
        canvas.paste(bot_strip, (0, bleed_px + h))
        return canvas

    left_strip = img.crop((0, 0, 1, h)).resize((bleed_px, h))
    right_strip = img.crop((w - 1, 0, w, h)).resize((bleed_px, h))
    canvas.paste(left_strip, (0, bleed_px))
    canvas.paste(right_strip, (bleed_px + w, bleed_px))

    top_strip = canvas.crop((0, bleed_px, new_w, bleed_px + 1)).resize((new_w, bleed_px))
    bottom_strip = canvas.crop((0, bleed_px + h - 1, new_w, bleed_px + h)).resize((new_w, bleed_px))
    canvas.paste(top_strip, (0, 0))
    canvas.paste(bottom_strip, (0, bleed_px + h))
    return canvas


def add_card_border(img: Image.Image, border_px: int, color_rgb: tuple[int, int, int]) -> Image.Image:
    """Draw a crisp solid border frame inside the outer edge of a card (preserves exact card size)."""
    if border_px <= 0:
        return img
    img = img.convert("RGB").copy()
    w, h = img.size
    bp = min(border_px, w // 4, h // 4)
    if bp <= 0:
        return img
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, w - 1, bp - 1], fill=color_rgb)
    draw.rectangle([0, h - bp, w - 1, h - 1], fill=color_rgb)
    draw.rectangle([0, 0, bp - 1, h - 1], fill=color_rgb)
    draw.rectangle([w - bp, 0, w - 1, h - 1], fill=color_rgb)
    return img


def adjust_print_brightness_gamma(img: Image.Image, brightness_pct: float = 0.0) -> Image.Image:
    """Fast 256-LUT midtone gamma/brightness compensation for home inkjet printers (-30%..+35%)."""
    if abs(brightness_pct) < 0.5:
        return img
    pct = max(-35.0, min(40.0, float(brightness_pct)))
    # Positive pct -> gamma < 1 lifts midtones/shadows gently without clipping pure white
    gamma = max(0.55, min(1.65, 1.0 - (pct / 100.0) * 0.9))
    gain = 1.0 + (pct / 100.0) * 0.25
    lut = [max(0, min(255, int(round(((i / 255.0) ** gamma) * 255.0 * gain)))) for i in range(256)]
    src = img.convert("RGB")
    return src.point(lut * 3)


def estimate_image_dpi(img_w: int, img_h: int, target_w_mm: float, target_h_mm: float) -> float:
    """Estimate effective print DPI of an image at a given physical target size (mm)."""
    if target_w_mm <= 0 or target_h_mm <= 0:
        return 0.0
    return min(img_w / (target_w_mm / 25.4), img_h / (target_h_mm / 25.4))


def fit_image_to_rect(
    img: Image.Image,
    target_w: int,
    target_h: int,
    mode: str = "cover",
    rotation: int = 0,
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    bg_rgba: tuple[int, int, int, int] = (255, 255, 255, 0),
) -> Image.Image:
    """
    Transform and composite an artwork image onto a (target_w, target_h) RGBA surface.

    - mode: 'cover' | 'contain' | 'stretch'
    - rotation: clockwise degrees (0, 90, 180, 270)
    - zoom: scale multiplier (> 0.1)
    - pan_x / pan_y: offset expressed as fraction of target width/height (-1.0..1.0)
    """
    target_w = max(1, int(target_w))
    target_h = max(1, int(target_h))
    src = img.convert("RGBA")

    rot = int(rotation) % 360
    if rot:
        # PIL rotate is counter-clockwise, so negate for intuitive clockwise degrees
        src = src.rotate(-rot, expand=True, resample=Image.BICUBIC)

    sw, sh = src.size
    zoom = max(0.1, min(8.0, float(zoom)))

    if mode == "stretch":
        rw = max(1, int(round(target_w * zoom)))
        rh = max(1, int(round(target_h * zoom)))
    else:
        scale_w = target_w / max(1, sw)
        scale_h = target_h / max(1, sh)
        base_scale = max(scale_w, scale_h) if mode == "cover" else min(scale_w, scale_h)
        s = base_scale * zoom
        rw = max(1, int(round(sw * s)))
        rh = max(1, int(round(sh * s)))

    resized = src.resize((rw, rh), Image.LANCZOS)
    canvas = Image.new("RGBA", (target_w, target_h), bg_rgba)
    cx = int(round((target_w - rw) / 2.0 + pan_x * target_w))
    cy = int(round((target_h - rh) / 2.0 + pan_y * target_h))
    canvas.alpha_composite(resized, (cx, cy))
    return canvas


def load_truetype_font(size_px: int, bold: bool = True) -> ImageFont.ImageFont:
    """Load a crisp TrueType font on Windows (falls back gracefully to Pillow default)."""
    size_px = max(6, int(size_px))
    win_fonts = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf", "bahnschrift.ttf", "calibrib.ttf", "segoeui.ttf", "arial.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "bahnschrift.ttf", "calibri.ttf"]
    )
    for fname in candidates:
        fp = os.path.join(win_fonts, fname)
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=size_px)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size_px)
    except Exception:
        return ImageFont.load_default()
