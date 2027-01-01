"""Comprehensive automated tests for Ultimate PnP Studio engines and GUI navigation."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.image_utils import (
    ThumbnailCache,
    add_bleed,
    add_card_border,
    adjust_print_brightness_gamma,
    estimate_image_dpi,
    fit_image_to_rect,
    whiten_card_corners,
)
from core.pdf_utils import create_pdf
from core.settings import DEFAULT_PROFILE_NAME, PrinterProfile, SettingsManager, get_settings
from engine.board_splitter import (
    BoardSplitConfig,
    choose_optimal_paper_orientation,
    compute_board_tile_plan,
    export_board_pdf,
)
from engine.booklet_engine import (
    BookletConfig,
    build_booklet_plan,
    build_padded_page_sequence,
    compute_saddle_spreads,
    export_booklet_pdf,
)
from engine.box_3d_preview import (
    build_box_3d_quads,
    build_face_texture_map,
    render_box_3d_image,
)
from engine.box_exporter import (
    BoxExportConfig,
    FaceStyle,
    calculate_tiling,
    export_box_pdf,
    export_box_png,
    export_box_svg,
    render_net_raster,
)
from engine.box_geometry import (
    build_box_with_lid_nets,
    build_card_box_net,
    build_deck_divider_net,
    build_slipcase_net,
    build_token_tray_net,
    calculate_deck_box_dims,
    calculate_foamcore_insert,
    point_in_polygon,
)
from engine.card_prototyper import (
    CardSpec,
    PrototypeConfig,
    export_prototype_cards,
    load_cards_csv,
    render_prototype_card,
    sample_cards,
    save_cards_csv,
)
from engine.pdf_extractor import (
    export_pdf_grid_cards,
    get_pdf_page_info,
    parse_page_selection,
    render_pdf_page,
    save_embedded_images,
    scan_embedded_images,
)
from engine.pdf_tools import (
    ImageToPdfConfig,
    compute_image_page_layout,
    generate_duplex_calibration_pdf,
    images_to_pdf,
    interleave_front_back_pdfs,
    merge_pdfs,
    shift_pdf_pages,
    transform_pdf_pages,
)
from engine.sheet_splitter import (
    SplitConfig,
    compute_cell_boxes,
    compute_uniform_cuts,
    detect_empty_cells,
    export_split_cells,
    resolve_cell_stems,
)
from engine.token_engine import (
    TokenItem,
    TokenSheetConfig,
    compute_token_layout,
    export_token_pdf,
)
from engine.tts_json import format_decklist_txt, parse_tts_json_data
from views.proxy_maker import compute_full_grid_cut_segments, compute_outer_corner_cut_segments, natural_sort_key


class TestImageUtils(unittest.TestCase):
    def test_thumbnail_cache_lru_and_downscale(self):
        with tempfile.TemporaryDirectory() as td:
            cache = ThumbnailCache(max_items=3, max_dim=120)
            paths = []
            for i in range(5):
                p = os.path.join(td, f"img_{i}.png")
                Image.new("RGB", (600, 900), (i * 40, 100, 150)).save(p)
                paths.append(p)
                im = cache.get_preview(p)
                self.assertLessEqual(max(im.size), 120)
            self.assertEqual(len(cache), 3)

    def test_bleed_and_shared_corner_mask(self):
        im = Image.new("RGB", (100, 140), (20, 40, 200))
        bled = add_bleed(im, 10)
        self.assertEqual(bled.size, (120, 160))
        # Outer edge pixel matches cloned color
        self.assertEqual(bled.getpixel((0, 0)), (20, 40, 200))
        rounded = whiten_card_corners(bled, 10, 100, 140, radius_px=12, ss=2)
        # Exact card corner (10, 10) is whitened while center remains blue
        self.assertEqual(rounded.getpixel((10, 10)), (255, 255, 255))
        self.assertEqual(rounded.getpixel((60, 80)), (20, 40, 200))

    def test_fit_image_modes(self):
        src = Image.new("RGB", (200, 100), (255, 0, 0))
        out = fit_image_to_rect(src, 100, 100, mode="cover", rotation=90, zoom=1.2, pan_x=0.1)
        self.assertEqual(out.size, (100, 100))


class TestBoxGeometryAndExport(unittest.TestCase):
    def test_card_box_geometry_and_hit_testing(self):
        net = build_card_box_net(66.0, 91.5, 22.0, open_both_ends=True)
        self.assertGreater(net.width_mm, 180.0)
        self.assertGreater(net.height_mm, 150.0)
        for key in ("W", "H", "D", "glue_tab", "tuck_len", "notch_r"):
            self.assertIn(key, net.dim_anchors)
            self.assertTrue(len(net.dim_anchors[key]) >= 1)
        front = net.get_face("front")
        self.assertIsNotNone(front)
        cx, cy = front.center
        self.assertTrue(point_in_polygon(cx, cy, front.polygon))

    def test_box_with_lid_clearance_math(self):
        lid, base = build_box_with_lid_nets(100.0, 140.0, 35.0, 25.0, paper_thickness_mm=0.5, clearance_mm=2.0)
        base_floor = base.get_face("base_center")
        lid_top = lid.get_face("lid_center")
        self.assertAlmostEqual(base_floor.rect[2], 100.0)
        self.assertAlmostEqual(base_floor.rect[3], 140.0)
        # delta = 2*0.5 + 2.0 = 3.0 mm
        self.assertAlmostEqual(lid_top.rect[2], 103.0)
        self.assertAlmostEqual(lid_top.rect[3], 143.0)

    def test_card_stack_calculator(self):
        w1, h1, d1 = calculate_deck_box_dims(63.5, 88.9, 60, sleeved=False)
        w2, h2, d2 = calculate_deck_box_dims(63.5, 88.9, 60, sleeved=True)
        self.assertGreater(w2, w1)
        self.assertGreater(h2, h1)
        self.assertGreater(d2, d1)

    def test_fold_safe_bleed_and_all_exports(self):
        with tempfile.TemporaryDirectory() as td:
            art_path = os.path.join(td, "art.png")
            Image.new("RGB", (300, 420), (10, 180, 90)).save(art_path)

            net = build_card_box_net(66.0, 91.0, 22.0)
            styles = {
                "front": FaceStyle(image_path=art_path, text="HEROES", text_size_pt=14, text_color="#FFFFFF"),
                "left_side": FaceStyle(bg_color="#223344", text="SPINE", text_size_pt=10),
            }
            cfg = BoxExportConfig(page_size_name="A4 Yatay", dpi=150, bleed_mm=2.0, poster_tiling=False)

            # 1. Verify artwork does NOT leak across fold from front to right_side
            raster = render_net_raster(net, styles, cfg, dpi=100)
            px_per_mm = 100.0 / 25.4
            rs = net.get_face("right_side")
            rx = int(round((rs.center[0] + cfg.bleed_mm) * px_per_mm))
            ry = int(round((rs.center[1] + cfg.bleed_mm) * px_per_mm))
            self.assertEqual(raster.getpixel((rx, ry)), (255, 255, 255))

            # 2. Single-page PDF
            pdf_path = os.path.join(td, "tuck.pdf")
            pages = export_box_pdf([net], styles, cfg, pdf_path)
            self.assertEqual(pages, 1)
            self.assertTrue(os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 1000)

            # 3. Multi-page poster tiling PDF on oversized Box with Lid
            lid, base = build_box_with_lid_nets(220.0, 240.0, 45.0, 35.0)
            tile_cfg = BoxExportConfig(page_size_name="A4 Dikey", dpi=96, bleed_mm=2.0, poster_tiling=True, tile_overlap_mm=10.0)
            plan = calculate_tiling(lid, tile_cfg)
            self.assertFalse(plan.fits_single_page)
            self.assertGreater(len(plan.tiles), 1)
            tiled_pdf = os.path.join(td, "tiled_lid.pdf")
            t_pages = export_box_pdf([lid], {}, tile_cfg, tiled_pdf)
            self.assertEqual(t_pages, len(plan.tiles))

            # 4. Valid XML SVG export
            svg_path = os.path.join(td, "tuck.svg")
            export_box_svg(net, styles, cfg, svg_path)
            tree = ET.parse(svg_path)
            root_el = tree.getroot()
            self.assertTrue(root_el.tag.endswith("svg"))

            # 5. PNG export
            png_path = os.path.join(td, "tuck.png")
            w_px, h_px = export_box_png(net, styles, cfg, png_path)
            self.assertGreater(w_px, 500)
            self.assertTrue(os.path.isfile(png_path))


class TestSheetSplitter(unittest.TestCase):
    def test_tts_10x7_split_empty_detection_trim_and_naming(self):
        with tempfile.TemporaryDirectory() as td:
            # Build synthetic 10x7 TTS raw sheet (1000x980) with 55 colorful cards + 14 solid black empty + slot 70 back
            sheet = Image.new("RGB", (1000, 980), (0, 0, 0))
            draw = ImageDraw.Draw(sheet)
            for idx in range(55):
                r, c = divmod(idx, 10)
                x0, y0 = c * 100, r * 140
                draw.rectangle([x0 + 8, y0 + 8, x0 + 92, y0 + 132], fill=(40 + (idx * 3) % 200, 120, 210))
                draw.ellipse([x0 + 25, y0 + 35, x0 + 75, y0 + 95], fill=(240, 200, 50))
            # Slot 69 (70th card): card back pattern
            draw.rectangle([908, 848, 992, 972], fill=(150, 30, 60))
            draw.line([910, 850, 990, 970], fill=(255, 255, 255), width=6)

            src_path = os.path.join(td, "tts_raw.png")
            sheet.save(src_path)

            cfg = SplitConfig(
                rows=7,
                cols=10,
                trim_x=4,
                trim_y=6,
                output_format="PNG",
                prefix="Card_",
                zero_pad=True,
                last_is_card_back=True,
            )
            boxes = compute_cell_boxes(1000, 980, cfg)
            self.assertEqual(len(boxes), 70)
            # Each cell is 100x140 minus trim (4*2=8, 6*2=12) => 92x128
            self.assertEqual(boxes[0].crop_rect, (4, 6, 96, 134))

            empties = detect_empty_cells(sheet, cfg)
            self.assertEqual(empties, set(range(55, 69)))

            custom_names = {0: "Dragon King", 1: "Dragon King", 2: "Fire/Bolt?"}
            stems = resolve_cell_stems(70, custom_names, empties, cfg)
            self.assertEqual(stems[0], "Dragon King")
            self.assertEqual(stems[1], "Dragon King_2")  # deduplicated safely
            self.assertEqual(stems[2], "Fire_Bolt_")     # sanitized safely
            self.assertEqual(stems[3], "Card_04")        # zero-padded + prefix
            self.assertEqual(stems[69], "card_back")     # TTS last slot back rule

            out_dir = os.path.join(td, "out")
            res = export_split_cells(src_path, out_dir, cfg, custom_names, empties)
            self.assertEqual(res.saved_count, 56)
            self.assertEqual(res.skipped_count, 14)
            self.assertEqual(len(res.errors), 0)
            self.assertIsNotNone(res.card_back_file)
            self.assertTrue(os.path.isfile(res.card_back_file))
            with Image.open(os.path.join(out_dir, "Dragon King.png")) as card0:
                self.assertEqual(card0.size, (92, 128))

    def test_custom_movable_cut_lines_exact_pixel_slices(self):
        with tempfile.TemporaryDirectory() as td:
            sheet = Image.new("RGB", (300, 200), (20, 40, 60))
            src = os.path.join(td, "uneven.png")
            sheet.save(src)

            # Uneven manual vertical/horizontal cut lines (col 0 = 97px, col 1 = 105px, col 2 = 98px)
            cfg = SplitConfig(
                rows=2,
                cols=3,
                output_format="PNG",
                custom_x_cuts=[0, 97, 202, 300],
                custom_y_cuts=[0, 95, 200],
            )
            boxes = compute_cell_boxes(300, 200, cfg)
            self.assertEqual(boxes[0].crop_rect, (0, 0, 97, 95))
            self.assertEqual(boxes[1].crop_rect, (97, 0, 202, 95))
            self.assertEqual(boxes[5].crop_rect, (202, 95, 300, 200))

            out_dir = os.path.join(td, "out")
            res = export_split_cells(src, out_dir, cfg, {}, set())
            self.assertEqual(res.saved_count, 6)
            with Image.open(os.path.join(out_dir, "2.png")) as im2:
                self.assertEqual(im2.size, (105, 95))

    def test_natural_sort_key_order(self):
        names = ["10.png", "2.png", "1.png", "20.png", "3.png", "card_12.png", "card_2.png"]
        self.assertEqual(
            sorted(names, key=natural_sort_key),
            ["1.png", "2.png", "3.png", "10.png", "20.png", "card_2.png", "card_12.png"],
        )

    def test_partial_page_full_grid_cut_segments(self):
        # 7 cards on a 3x3 A4 mirrored back page (empty bottom-left slots (2,0) & (2,1))
        kw, kh = 63.5, 88.9
        pw, ph = 210.0, 297.0
        ox = (pw - 3 * kw) / 2.0
        oy = (ph - 3 * kh) / 2.0
        segs = compute_full_grid_cut_segments(
            ox, oy, pw, ph, gap=0.0, rows=3, cols=3, kart_w=kw, kart_h=kh, actual_count=7, mirror=True, overhang_mm=16.0
        )
        # 4 vertical + 4 horizontal = 8 segments
        self.assertEqual(len(segs), 8)
        v_segs = [s for s in segs if abs(s[0] - s[2]) < 1e-6]
        h_segs = [s for s in segs if abs(s[1] - s[3]) < 1e-6]
        # Leftmost two vertical lines (ci=0, ci=1) stop 16mm below row 1, NOT at bottom of row 2
        row1_bot = oy + 2 * kh
        self.assertAlmostEqual(v_segs[0][3], row1_bot + 16.0, places=2)
        self.assertAlmostEqual(v_segs[1][3], row1_bot + 16.0, places=2)
        # Rightmost two vertical lines (ci=2, ci=3) touch card 7 in row 2 -> reach page bottom
        self.assertAlmostEqual(v_segs[2][3], ph, places=2)
        self.assertAlmostEqual(v_segs[3][3], ph, places=2)
        # Bottommost horizontal line (ri=3) only touches col 2 -> starts 16mm left of col 2, NOT at x=0
        col2_left = ox + 2 * kw
        self.assertAlmostEqual(h_segs[3][0], col2_left - 16.0, places=2)
        self.assertAlmostEqual(h_segs[3][2], pw, places=2)

        # 1 card on a 3x3 page: only 2 vertical + 2 horizontal lines (none on empty cols/rows)
        segs1 = compute_full_grid_cut_segments(
            ox, oy, pw, ph, gap=0.0, rows=3, cols=3, kart_w=kw, kart_h=kh, actual_count=1, mirror=False, overhang_mm=16.0
        )
        self.assertEqual(len(segs1), 4)

    def test_outer_corner_cut_segments_inward_plus_outward(self):
        kw, kh = 63.5, 88.9
        pw, ph = 210.0, 297.0
        ox = (pw - 3 * kw) / 2.0
        oy = (ph - 3 * kh) / 2.0
        segs = compute_outer_corner_cut_segments(
            ox, oy, pw, ph, gap=0.0, cols=3, kart_w=kw, kart_h=kh, actual_count=7, mirror=True, mark_len_mm=3.0, overhang_mm=16.0
        )
        self.assertGreater(len(segs), 16)
        # Verify outward extension reaches page top (y=0) and left margin (x=0)
        self.assertTrue(any(abs(y1) < 1e-4 or abs(y2) < 1e-4 for _, y1, _, y2 in segs))
        self.assertTrue(any(abs(x1) < 1e-4 or abs(x2) < 1e-4 for x1, _, x2, _ in segs))
        # Verify bottom-left empty area (y > oy + 2*kh + 16.5 and x < ox + 2*kw - 16.5) has NO segments
        for x1, y1, x2, y2 in segs:
            self.assertFalse(
                max(x1, x2) < ox + 2 * kw - 17.0 and max(y1, y2) > oy + 2 * kh + 17.0
            )


class TestGuiSmoke(unittest.TestCase):
    def test_full_navigation_and_cross_module_handoffs(self):
        import tkinter as tk
        from main import UltimatePnPApp

        root = tk.Tk()
        root.withdraw()
        try:
            app = UltimatePnPApp(root)
            root.update_idletasks()
            self.assertEqual(app._active_id, "home")

            # Open each module and exercise core UI actions
            proxy = app.open_module("proxy")
            root.update_idletasks()
            self.assertEqual(app._active_id, "proxy")

            box = app.open_module("box")
            root.update_idletasks()
            box._render_canvas()
            # Direct on-canvas [+ Görsel] upload badge rects must be populated for panels
            self.assertGreater(len(box._upload_btn_rects), 0)
            fid0, bx0, by0, bx1, by1 = box._upload_btn_rects[0]
            self.assertEqual(box._hit_test_upload_btn((bx0 + bx1) / 2, (by0 + by1) / 2), fid0)

            box._set_dim_highlight("W")
            box.box_type.set("lid_box")
            box._on_box_type_changed()
            root.update_idletasks()

            splitter = app.open_module("splitter")
            root.update_idletasks()
            self.assertEqual(app._active_id, "splitter")

            # Exercise splitter movable cut lines + extreme 16x zoom alignment + live pan
            with tempfile.TemporaryDirectory() as td_sp:
                sp_img = Image.new("RGB", (1000, 700), (40, 80, 120))
                sp_path = os.path.join(td_sp, "sheet.png")
                sp_img.save(sp_path)
                splitter._on_source_loaded(sp_path, (1000, 700), sp_img)
                splitter.rows_var.set(2)
                splitter.cols_var.set(2)
                splitter._on_grid_shape_changed()
                splitter._render_full()
                self.assertEqual(splitter._x_cuts, [0, 500, 1000])

                # Select middle vertical line & nudge +1px then -10px
                splitter._selected_line = ("v", 1)
                splitter._nudge_selected_line("v", 1)
                self.assertEqual(splitter._x_cuts[1], 501)
                splitter._nudge_selected_line("v", -10)
                self.assertEqual(splitter._x_cuts[1], 491)
                self.assertTrue(splitter._has_custom_cuts)

                # Zoom to max (16x) and confirm viewport crop stays exact without drift
                splitter._zoom_factor = 16.0
                splitter._auto_fit = False
                splitter._render_full()
                self.assertIsNotNone(splitter._viewport_photo)
                sx, _ = splitter._orig_to_screen(491, 0)
                ox_back, _ = splitter._screen_to_orig(sx, 0)
                self.assertAlmostEqual(ox_back, 491.0, places=4)

            # Exercise cross-module handoffs
            app.handoff_proxy_to_box(63.5, 88.9, 54)
            root.update_idletasks()
            self.assertEqual(app._active_id, "box")
            self.assertEqual(box.box_type.get(), "card_box")

            with tempfile.TemporaryDirectory() as td:
                Image.new("RGB", (100, 140), (30, 90, 180)).save(os.path.join(td, "hero.png"))
                back_p = os.path.join(td, "card_back.png")
                Image.new("RGB", (100, 140), (90, 20, 40)).save(back_p)
                app.handoff_split_to_proxy(td, card_back_path=back_p)
                root.update_idletasks()
                self.assertEqual(app._active_id, "proxy")
                self.assertIn(back_p, proxy.card_back_paths)

            app.open_module("home")
            root.update_idletasks()
            self.assertEqual(app._active_id, "home")

            # Also verify parallel deduplicated double-sided Proxy PDF generation + duplex offset
            with tempfile.TemporaryDirectory() as td:
                c1 = os.path.join(td, "Knight.png")
                c2 = os.path.join(td, "Mage.png")
                bk = os.path.join(td, "Back.png")
                Image.new("RGB", (300, 420), (30, 80, 170)).save(c1)
                Image.new("RGB", (300, 420), (170, 40, 90)).save(c2)
                Image.new("RGB", (300, 420), (25, 25, 35)).save(bk)

                proxy.file_index = {"Knight": c1, "Mage": c2}
                proxy.current_folder_files = [c1, c2]
                proxy.images_path = [td]
                proxy.card_back_paths = [bk]
                proxy.default_back_index = 0
                proxy.selected_dpi.set(150)
                proxy.bleed_mm.set(1.0)
                proxy.corner_radius_mm.set(2.5)
                proxy.back_offset_x_mm.set(0.75)
                proxy.back_offset_y_mm.set(-0.5)
                out_pdf = os.path.join(td, "deck.pdf")
                proxy.output_path.set(out_pdf)
                # Suppress dialog popups during headless unit test
                proxy.islem_bitir = lambda ok, *_a: None
                proxy.pdf_olustur_islem("4 Knight\n3 Mage\n")
                self.assertTrue(os.path.isfile(out_pdf) and os.path.getsize(out_pdf) > 2000)

                # Verify Gutterfold horizontal & vertical PDF export + mirror bleed + border + brightness
                proxy.layout_mode.set("gutterfold")
                proxy.gutterfold_dir.set("horizontal")
                proxy.bleed_mode.set("mirror")
                proxy.border_mm.set(1.0)
                proxy.print_brightness_pct.set(10.0)
                gf_h_pdf = os.path.join(td, "gutterfold_h.pdf")
                proxy.output_path.set(gf_h_pdf)
                proxy.pdf_olustur_islem("2 Knight\n1 Mage\n")
                self.assertTrue(os.path.isfile(gf_h_pdf) and os.path.getsize(gf_h_pdf) > 2000)
                n_gfh, _ = get_pdf_page_info(gf_h_pdf)
                self.assertEqual(n_gfh, 1)  # 3 horizontal gutterfold pairs fit on 1 A4 page!

                proxy.gutterfold_dir.set("vertical")
                gf_v_pdf = os.path.join(td, "gutterfold_v.pdf")
                proxy.output_path.set(gf_v_pdf)
                proxy.pdf_olustur_islem("2 Knight\n1 Mage\n")
                self.assertTrue(os.path.isfile(gf_v_pdf) and os.path.getsize(gf_v_pdf) > 2000)
                n_gfv, _ = get_pdf_page_info(gf_v_pdf)
                self.assertEqual(n_gfv, 1)  # 3 vertical gutterfold pairs fit on 1 A4 page!

            # Open new Faz 1 & Faz 2 modules & verify live previews + profile sync
            pdf_ext = app.open_module("pdf_extract")
            root.update_idletasks()
            self.assertEqual(app._active_id, "pdf_extract")

            booklet = app.open_module("booklet")
            root.update_idletasks()
            self.assertEqual(app._active_id, "booklet")
            booklet.fmt_var.set("A6")
            booklet._rebuild_plan_and_preview()
            booklet.fmt_var.set("A7")
            booklet._rebuild_plan_and_preview()

            board = app.open_module("board")
            root.update_idletasks()
            self.assertEqual(app._active_id, "board")
            board._redraw_canvas()

            tokens = app.open_module("tokens")
            root.update_idletasks()
            self.assertEqual(app._active_id, "tokens")
            tokens.kind_var.set("hex")
            tokens._on_kind_changed()
            tokens.kind_var.set("standee")
            tokens._on_kind_changed()

            proto = app.open_module("prototyper")
            root.update_idletasks()
            self.assertEqual(app._active_id, "prototyper")
            proto._render_preview()

            # Verify Box Designer 3D interactive preview & new templates
            app.open_module("box")
            for bt in ("card_box", "lid_box", "slipcase", "token_tray", "divider"):
                box.box_type.set(bt)
                box._on_box_type_changed()
                box.preview_mode.set("3d")
                box._on_preview_mode_changed()
                self.assertIsNotNone(box._photo_3d)
            box.preview_mode.set("2d")
            box._on_preview_mode_changed()

            # Verify CSV Prototype -> Proxy handoff populates folder & decklist counts
            with tempfile.TemporaryDirectory() as td_pr:
                out_files, _dp, dtxt = export_prototype_cards(sample_cards()[:2], td_pr, PrototypeConfig(dpi=100))
                self.assertEqual(len(out_files), 2)
                app.handoff_prototype_to_proxy(td_pr, decklist_text=dtxt)
                root.update_idletasks()
                self.assertEqual(app._active_id, "proxy")
                self.assertIn("Ateş Topu", proxy.text_input.get("1.0", tk.END))

            pdf_tools = app.open_module("pdf_tools")
            root.update_idletasks()
            self.assertEqual(app._active_id, "pdf_tools")
            pdf_tools._redraw_preview()

            # Exercise Tab 4 (Images -> PDF) live preview in PdfToolsView
            with tempfile.TemporaryDirectory() as td_img:
                im_p = os.path.join(td_img, "sample.png")
                Image.new("RGB", (600, 400), (50, 120, 200)).save(im_p, dpi=(150, 150))
                pdf_tools.notebook.select(3)
                pdf_tools._add_images_to_list([im_p])
                pdf_tools.img_size_family.set("native")
                pdf_tools._toggle_img_size_ui()
                root.update_idletasks()
                pdf_tools._redraw_preview()
                pdf_tools.notebook.select(0)

            test_prof_name = "__Test_Printer_Unit__"
            try:
                pdf_tools.prof_name_var.set(test_prof_name)
                pdf_tools.prof_x_var.set(1.25)
                pdf_tools.prof_y_var.set(-0.75)
                pdf_tools._save_printer_profile()
                root.update_idletasks()
                app.handoff_profile_to_proxy(test_prof_name)
                root.update_idletasks()
                self.assertEqual(app._active_id, "proxy")
                self.assertAlmostEqual(proxy.back_offset_x_mm.get(), 1.25, places=2)
                self.assertAlmostEqual(proxy.back_offset_y_mm.get(), -0.75, places=2)
            finally:
                get_settings().delete_profile(test_prof_name)

            # Verify live TR -> EN -> TR language switcher across Home Hub & all 9 modules
            from core.i18n import get_lang
            orig_lang = get_lang()
            try:
                app.open_module("box")
                app.switch_language("en")
                root.update_idletasks()
                self.assertEqual(get_lang(), "en")
                self.assertEqual(app._nav_buttons["box"].cget("text"), "Box 3D")
                self.assertIn("Box Designer", root.title())
                for m_id in ("home", "proxy", "box", "splitter", "pdf_extract", "booklet", "board", "tokens", "prototyper", "pdf_tools"):
                    app.open_module(m_id)
                    root.update_idletasks()
                    self.assertEqual(app._active_id, m_id)
                app.switch_language("tr")
                root.update_idletasks()
                self.assertEqual(get_lang(), "tr")
                self.assertEqual(app._nav_buttons["box"].cget("text"), "Kutu 3D")
            finally:
                if get_lang() != orig_lang:
                    app.switch_language(orig_lang)
        finally:
            root.destroy()
            from core import widgets as _cw
            _cw._RR_CACHE.clear()


class TestFaz1CoreAndSettings(unittest.TestCase):
    def test_settings_manager_profiles_and_subscribers(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            mgr = SettingsManager(path=sp)
            hits = []
            mgr.subscribe(lambda: hits.append(1))

            self.assertEqual(len(mgr.list_profiles()), 1)
            self.assertFalse(mgr.delete_profile(DEFAULT_PROFILE_NAME))

            mgr.upsert_profile(PrinterProfile(name="Laser Ev", offset_x_mm=1.5, offset_y_mm=-0.8))
            self.assertEqual(len(hits), 1)
            self.assertEqual(len(mgr.list_profiles()), 2)

            # Reload from disk
            mgr2 = SettingsManager(path=sp)
            p = mgr2.get_profile("Laser Ev")
            self.assertIsNotNone(p)
            self.assertAlmostEqual(p.offset_x_mm, 1.5)
            self.assertAlmostEqual(p.offset_y_mm, -0.8)

            self.assertTrue(mgr2.delete_profile("Laser Ev"))
            self.assertIsNone(mgr2.get_profile("Laser Ev"))

    def test_mirror_bleed_border_brightness_and_dpi(self):
        # Gradient image to distinguish mirror bleed from clone bleed
        im = Image.new("RGB", (40, 60), (0, 0, 0))
        px = im.load()
        for x in range(40):
            for y in range(60):
                px[x, y] = (x * 6, y * 4, 120)

        mirrored = add_bleed(im, 8, mode="mirror")
        self.assertEqual(mirrored.size, (56, 76))
        # Left mirrored strip: x=7 mirrors inner x=8 (orig x=0), x=0 mirrors orig x=7
        self.assertEqual(mirrored.getpixel((7, 8)), im.getpixel((0, 0)))
        self.assertEqual(mirrored.getpixel((0, 8)), im.getpixel((7, 0)))

        # Card border preserves size & frames edges cleanly
        bordered = add_card_border(im, 4, (10, 20, 30))
        self.assertEqual(bordered.size, (40, 60))
        self.assertEqual(bordered.getpixel((0, 0)), (10, 20, 30))
        self.assertEqual(bordered.getpixel((39, 59)), (10, 20, 30))

        # Brightness boost brightens midtones
        mid = Image.new("RGB", (20, 20), (100, 100, 100))
        bright = adjust_print_brightness_gamma(mid, +20.0)
        self.assertGreater(bright.getpixel((10, 10))[0], 115)

        # DPI estimation for standard poker card (63.5 x 88.9 mm = 2.5 x 3.5 in)
        self.assertAlmostEqual(estimate_image_dpi(750, 1050, 63.5, 88.9), 300.0, places=1)


class TestPdfExtractor(unittest.TestCase):
    def test_page_selection_parser(self):
        self.assertEqual(parse_page_selection("all", "", 5), [0, 1, 2, 3, 4])
        self.assertEqual(parse_page_selection("odd", "", 5), [0, 2, 4])
        self.assertEqual(parse_page_selection("even", "", 5), [1, 3])
        self.assertEqual(parse_page_selection("custom", "1, 3-5, 2, 99", 5), [0, 2, 3, 4, 1])

    def test_embedded_extraction_and_grid_ripping(self):
        with tempfile.TemporaryDirectory() as td:
            # Create two distinct card images
            img_a = os.path.join(td, "cardA.jpg")
            img_b = os.path.join(td, "cardB.jpg")
            a = Image.new("RGB", (180, 250), (30, 110, 210))
            ImageDraw.Draw(a).rectangle([20, 20, 160, 230], fill=(240, 200, 60))
            a.save(img_a, quality=92)
            b = Image.new("RGB", (180, 250), (190, 40, 90))
            ImageDraw.Draw(b).ellipse([30, 40, 150, 210], fill=(40, 210, 150))
            b.save(img_b, quality=92)

            # Build 2-page PDF: Page 1 has 2x2 grid (3x cardA + 1x cardB), Page 2 has 1x cardB + 3 empty slots
            pdf_path = os.path.join(td, "pnp_cards.pdf")
            pdf = create_pdf(210.0, 297.0, "A4", "P")
            pdf.add_page()
            pdf.image(img_a, x=20, y=20, w=80, h=110)
            pdf.image(img_a, x=110, y=20, w=80, h=110)
            pdf.image(img_a, x=20, y=140, w=80, h=110)
            pdf.image(img_b, x=110, y=140, w=80, h=110)
            pdf.add_page()
            pdf.image(img_b, x=20, y=20, w=80, h=110)
            pdf.output(pdf_path)

            n_pages, sizes = get_pdf_page_info(pdf_path)
            self.assertEqual(n_pages, 2)
            self.assertAlmostEqual(sizes[0][0], 210.0, delta=0.5)

            # Mode A: Lossless embedded extraction with dedup & count
            items = scan_embedded_images(pdf_path, page_indices=[0, 1], min_dim_px=50, deduplicate=True)
            self.assertEqual(len(items), 2)
            out_emb = os.path.join(td, "emb_out")
            saved = save_embedded_images(items, out_emb, format_mode="PNG", prefix="rip_", add_count_suffix=True)
            self.assertEqual(len(saved), 2)
            self.assertTrue(all(os.path.isfile(p) for p in saved))

            # Mode B: High-DPI PDF grid ripping on both pages with auto-empty skip
            out_grid = os.path.join(td, "grid_out")
            res = export_pdf_grid_cards(
                pdf_path=pdf_path,
                output_dir=out_grid,
                page_indices=[0, 1],
                rows=2,
                cols=2,
                dpi=120,
                output_format="PNG",
                prefix="card_",
                x_fracs=[20 / 210, 105 / 210, 190 / 210],
                y_fracs=[20 / 297, 135 / 297, 250 / 297],
                auto_skip_empty=True,
            )
            # Page 1: 4 cards + Page 2: 1 card (3 empty skipped!) = 5 saved, 3 skipped
            self.assertEqual(res.saved_count, 5)
            self.assertEqual(res.skipped_count, 3)
            self.assertEqual(len(res.errors), 0)

    def test_multi_pdf_embedded_and_grid_ripping(self):
        from engine.pdf_extractor import export_pdf_grid_cards_multi, scan_embedded_images_multi

        with tempfile.TemporaryDirectory() as td:
            img_a = os.path.join(td, "cardA.jpg")
            img_b = os.path.join(td, "cardB.jpg")
            img_c = os.path.join(td, "cardC.jpg")
            for p, col in ((img_a, (30, 110, 210)), (img_b, (190, 40, 90)), (img_c, (40, 180, 95))):
                im = Image.new("RGB", (180, 250), col)
                ImageDraw.Draw(im).rectangle([25, 25, 155, 225], fill=(240, 235, 220))
                im.save(p, quality=92)

            pdf1 = os.path.join(td, "pack_1.pdf")
            p1 = create_pdf(210.0, 297.0, "A4", "P")
            p1.add_page()
            p1.image(img_a, x=20, y=20, w=80, h=110)
            p1.image(img_b, x=110, y=20, w=80, h=110)
            p1.output(pdf1)

            pdf2 = os.path.join(td, "pack_2.pdf")
            p2 = create_pdf(210.0, 297.0, "A4", "P")
            p2.add_page()
            p2.image(img_b, x=20, y=20, w=80, h=110)   # duplicate across PDFs!
            p2.image(img_c, x=110, y=20, w=80, h=110)
            p2.output(pdf2)

            # Multi-PDF lossless embedded scan merges cardB across pack_1 & pack_2 -> 3 unique images!
            items = scan_embedded_images_multi([pdf1, pdf2], page_mode="all", min_dim_px=50, deduplicate=True)
            self.assertEqual(len(items), 3)
            self.assertEqual(sorted(it.usage_count for it in items), [1, 1, 2])
            self.assertEqual(items[0].source_name, "pack_1.pdf")

            # Multi-PDF grid ripper produces 4 continuous non-colliding files (2 from pdf1 + 2 from pdf2)
            out_grid = os.path.join(td, "multi_grid_out")
            res = export_pdf_grid_cards_multi(
                [pdf1, pdf2],
                page_mode="all",
                custom_expr="",
                output_dir=out_grid,
                dpi=100,
                rows=2,
                cols=2,
                x_fracs=[20 / 210, 105 / 210, 190 / 210],
                y_fracs=[20 / 297, 135 / 297, 250 / 297],
                prefix="card_",
                auto_skip_empty=True,
            )
            self.assertEqual(res.saved_count, 4)
            self.assertEqual(res.skipped_count, 4)
            self.assertEqual(len(set(res.output_files)), 4)
            self.assertEqual(len(res.errors), 0)

    def test_embedded_reorder_and_custom_names_export_exact_order(self):
        import io
        from engine.pdf_extractor import ExtractedImageItem

        def _make_item(uid: str, rgb: tuple[int, int, int], usage: int = 1, custom: str = "") -> ExtractedImageItem:
            im = Image.new("RGB", (60, 80), rgb)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            prev = im.copy()
            return ExtractedImageItem(
                uid=uid,
                index=1,
                width=60,
                height=80,
                ext=".png",
                usage_count=usage,
                first_page=1,
                raw_bytes=buf.getvalue(),
                preview_pil=prev,
                selected=True,
                custom_name=custom,
            )

        with tempfile.TemporaryDirectory() as td:
            # Red, Green, Blue, Yellow -> reordered to [Blue, Red(custom="Ejderha"), Green(custom="Ejderha"), Yellow]
            it_r = _make_item("r", (220, 30, 30), usage=1, custom="Ejderha")
            it_g = _make_item("g", (30, 200, 50), usage=1, custom="Ejderha")  # intentional duplicate custom name!
            it_b = _make_item("b", (30, 90, 230), usage=1, custom="")
            it_y = _make_item("y", (240, 210, 30), usage=3, custom="")

            reordered = [it_b, it_r, it_g, it_y]
            out_dir = os.path.join(td, "ordered_out")
            saved = save_embedded_images(reordered, out_dir, format_mode="PNG", add_count_suffix=True, prefix="card_")
            names = [os.path.basename(p) for p in saved]
            self.assertEqual(names, ["card_001.png", "Ejderha.png", "Ejderha_2.png", "card_004_x3.png"])

            # Verify exact pixel contents match the reordered card sequence!
            with Image.open(saved[0]) as im0:
                self.assertEqual(im0.getpixel((10, 10)), (30, 90, 230))   # Blue is card_001!
            with Image.open(saved[1]) as im1:
                self.assertEqual(im1.getpixel((10, 10)), (220, 30, 30))   # Red is Ejderha!
            with Image.open(saved[2]) as im2:
                self.assertEqual(im2.getpixel((10, 10)), (30, 200, 50))   # Green is Ejderha_2!
            with Image.open(saved[3]) as im3:
                self.assertEqual(im3.getpixel((10, 10)), (240, 210, 30))  # Yellow is card_004_x3!


class TestPdfTools(unittest.TestCase):
    def test_duplex_calibration_pdf_generation(self):
        with tempfile.TemporaryDirectory() as td:
            cal_pdf = os.path.join(td, "calibration.pdf")
            generate_duplex_calibration_pdf(cal_pdf, page_size_name="A4 Dikey")
            n, sizes = get_pdf_page_info(cal_pdf)
            self.assertEqual(n, 2)
            self.assertAlmostEqual(sizes[0][0], 210.0, delta=0.5)
            self.assertAlmostEqual(sizes[0][1], 297.0, delta=0.5)
            p1 = render_pdf_page(cal_pdf, 0, dpi=100)
            p2 = render_pdf_page(cal_pdf, 1, dpi=100)
            # Center of Page 2 must contain red target pixels
            cx, cy = p2.size[0] // 2, p2.size[1] // 2
            r, g, b = p2.getpixel((cx, cy))
            self.assertGreater(r, 150)
            self.assertLess(g, 90)
            self.assertGreater(p1.size[0], 700)

    def test_backalign_vector_shift_direction_and_page_selection(self):
        with tempfile.TemporaryDirectory() as td:
            # Build 2-page PDF with centered black square (50..90 mm, 60..100 mm) on both pages
            src = os.path.join(td, "src.pdf")
            pdf = create_pdf(210.0, 297.0, "A4", "P")
            for _ in range(2):
                pdf.add_page()
                pdf.set_fill_color(0, 0, 0)
                pdf.rect(50.0, 60.0, 40.0, 40.0, style="F")
            pdf.output(src)

            # Shift ONLY even pages (page 2) by +15 mm X (right) and +20 mm Y (down)
            dst = os.path.join(td, "shifted.pdf")
            shifted_cnt, total_cnt = shift_pdf_pages(src, dst, offset_x_mm=15.0, offset_y_mm=20.0, page_mode="even")
            self.assertEqual((shifted_cnt, total_cnt), (1, 2))

            def _black_bbox_mm(pdf_file: str, pg_idx: int) -> tuple[float, float]:
                im = render_pdf_page(pdf_file, pg_idx, dpi=72)
                w, h = im.size
                xs, ys = [], []
                px = im.load()
                for y in range(h):
                    for x in range(w):
                        if px[x, y][0] < 50:
                            xs.append(x)
                            ys.append(y)
                return (min(xs) * 25.4 / 72.0, min(ys) * 25.4 / 72.0)

            p1_before = _black_bbox_mm(src, 0)
            p1_after = _black_bbox_mm(dst, 0)
            p2_before = _black_bbox_mm(src, 1)
            p2_after = _black_bbox_mm(dst, 1)

            # Page 1 stayed unchanged
            self.assertAlmostEqual(p1_after[0], p1_before[0], delta=1.0)
            self.assertAlmostEqual(p1_after[1], p1_before[1], delta=1.0)
            # Page 2 shifted right by +15 mm and down by +20 mm
            self.assertAlmostEqual(p2_after[0] - p2_before[0], 15.0, delta=1.2)
            self.assertAlmostEqual(p2_after[1] - p2_before[1], 20.0, delta=1.2)

    def test_interleave_merge_and_page_transforms(self):
        with tempfile.TemporaryDirectory() as td:
            # 3-page fronts PDF (colorful rectangles) & 1-page back PDF
            f_pdf = os.path.join(td, "fronts.pdf")
            pf = create_pdf(210.0, 297.0, "A4", "P")
            for col in ((220, 40, 40), (40, 180, 60), (40, 80, 220)):
                pf.add_page()
                pf.set_fill_color(*col)
                pf.rect(30, 30, 100, 100, style="F")
            pf.output(f_pdf)

            b_pdf = os.path.join(td, "back.pdf")
            pb = create_pdf(210.0, 297.0, "A4", "P")
            pb.add_page()
            pb.set_fill_color(40, 40, 40)
            pb.rect(40, 40, 80, 80, style="F")
            pb.output(b_pdf)

            # Interleave 3 fronts + 1 repeating back -> 6 pages
            inter_out = os.path.join(td, "inter.pdf")
            n_int = interleave_front_back_pdfs(f_pdf, b_pdf, inter_out, repeat_single_back=True)
            self.assertEqual(n_int, 6)
            self.assertEqual(get_pdf_page_info(inter_out)[0], 6)

            # Merge 3 + 1 -> 4 pages
            mrg_out = os.path.join(td, "merged.pdf")
            n_mrg = merge_pdfs([f_pdf, b_pdf], mrg_out)
            self.assertEqual(n_mrg, 4)

            # Rotate page 1 by 90 deg -> portrait A4 becomes landscape (297 x 210)
            rot_out = os.path.join(td, "rot.pdf")
            transform_pdf_pages(f_pdf, rot_out, action="rotate", page_mode="custom", custom_expr="1", rotation_deg=90)
            _, r_sizes = get_pdf_page_info(rot_out)
            self.assertAlmostEqual(r_sizes[0][0], 297.0, delta=0.5)
            self.assertAlmostEqual(r_sizes[1][0], 210.0, delta=0.5)

            # Delete page 2 -> 2 pages left; Extract page 2 -> 1 page
            del_out = os.path.join(td, "del.pdf")
            self.assertEqual(transform_pdf_pages(f_pdf, del_out, action="delete", page_mode="custom", custom_expr="2"), 2)
            ext_out = os.path.join(td, "ext.pdf")
            self.assertEqual(transform_pdf_pages(f_pdf, ext_out, action="extract", page_mode="custom", custom_expr="2"), 1)
            rev_out = os.path.join(td, "rev.pdf")
            self.assertEqual(transform_pdf_pages(f_pdf, rev_out, action="reverse"), 3)

            # Grayscale playtest conversion produces neutral R≈G≈B pixels
            gray_out = os.path.join(td, "gray.pdf")
            self.assertEqual(transform_pdf_pages(f_pdf, gray_out, action="grayscale", grayscale_dpi=100), 3)
            g_img = render_pdf_page(gray_out, 0, dpi=72)
            r, g, b = g_img.getpixel((150, 150))  # inside the originally bright-red rectangle
            self.assertLessEqual(max(abs(r - g), abs(g - b)), 3)


class TestFaz2Features(unittest.TestCase):
    def test_images_to_pdf_a4_a5_and_native_max_a4(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Small square image (300x300 @ 300 DPI = 25.4x25.4 mm -> fits well below A4!)
            p_small = os.path.join(td, "small.png")
            Image.new("RGB", (300, 300), (40, 140, 220)).save(p_small, dpi=(300, 300))

            # 2. Oversized landscape image (4000x2000 @ 300 DPI = 338.7x169.3 mm -> exceeds A4 width 297!)
            p_land = os.path.join(td, "wide.png")
            Image.new("RGB", (4000, 2000), (220, 90, 50)).save(p_land, dpi=(300, 300))

            # 3. Oversized portrait image (2000x3500 @ 150 DPI = 338.7x592.7 mm -> exceeds A4 height 297!)
            p_port = os.path.join(td, "tall.png")
            Image.new("RGB", (2000, 3500), (60, 190, 110)).save(p_port, dpi=(150, 150))

            # Mode A: Native image size capped at A4 Auto (landscape -> max 297x210, portrait -> max 210x297)
            out_auto = os.path.join(td, "native_auto.pdf")
            cnt, dims = images_to_pdf(
                [p_small, p_land, p_port],
                out_auto,
                ImageToPdfConfig(page_mode="Kendi Boyutu (Maks. A4 Oto)", margin_mm=0.0, use_image_dpi=True),
            )
            self.assertEqual(cnt, 3)
            # Small stays exact ~25.4x25.4 mm
            self.assertAlmostEqual(dims[0][0], 25.4, delta=0.4)
            self.assertAlmostEqual(dims[0][1], 25.4, delta=0.4)
            # Landscape 2:1 capped to A4 Yatay width 297.0 -> height 148.5 mm!
            self.assertAlmostEqual(dims[1][0], 297.0, delta=0.4)
            self.assertAlmostEqual(dims[1][1], 148.5, delta=0.4)
            # Portrait 2000:3500 capped to A4 Dikey height 297.0 -> width 169.7 mm!
            self.assertAlmostEqual(dims[2][1], 297.0, delta=0.4)
            self.assertAlmostEqual(dims[2][0], 297.0 * (2000 / 3500), delta=0.5)

            # Mode B: Native size strictly capped at A4 Dikey (210x297)
            out_port_cap = os.path.join(td, "native_port_cap.pdf")
            _, dims_p = images_to_pdf(
                [p_land],
                out_port_cap,
                ImageToPdfConfig(page_mode="Kendi Boyutu (Maks. A4 Dikey)", use_image_dpi=True),
            )
            self.assertLessEqual(dims_p[0][0], 210.1)
            self.assertAlmostEqual(dims_p[0][0], 210.0, delta=0.4)
            self.assertAlmostEqual(dims_p[0][1], 105.0, delta=0.4)

            # Mode C: Fixed A5 Dikey with auto_orient=True (landscape flips to A5 Yatay 210x148!)
            out_a5 = os.path.join(td, "a5_auto.pdf")
            _, dims_a5 = images_to_pdf(
                [p_port, p_land],
                out_a5,
                ImageToPdfConfig(page_mode="A5 Dikey", auto_orient=True, fit_mode="cover", grayscale=True),
            )
            self.assertAlmostEqual(dims_a5[0][0], 148.0, delta=0.5)
            self.assertAlmostEqual(dims_a5[0][1], 210.0, delta=0.5)
            self.assertAlmostEqual(dims_a5[1][0], 210.0, delta=0.5)
            self.assertAlmostEqual(dims_a5[1][1], 148.0, delta=0.5)

            # Verify output PDFs are valid and renderable
            n_check, _ = get_pdf_page_info(out_auto)
            self.assertEqual(n_check, 3)

    def test_booklet_saddle_stitch_imposition_a5_a6_a7(self):
        # 6-page booklet -> pads to 8, keeping back cover (idx 5) as the last page!
        seq = build_padded_page_sequence(6, keep_back_cover_last=True)
        self.assertEqual(seq, [0, 1, 2, 3, 4, None, None, 5])
        spreads = compute_saddle_spreads(6, keep_back_cover_last=True)
        # Sheet 0 Front = [BackCover(5) | FrontCover(0)], Sheet 0 Back = [P2(1) | Blank(None)]
        self.assertEqual(spreads[0], ((5, 0), (1, None)))
        # Sheet 1 Front = [Blank(None) | P3(2)], Sheet 1 Back = [P4(3) | P5(4)]
        self.assertEqual(spreads[1], ((None, 2), (3, 4)))

        with tempfile.TemporaryDirectory() as td:
            # Build synthetic 6-page A5 source rulebook PDF
            src_pdf = os.path.join(td, "rulebook_6p.pdf")
            pdf = create_pdf(148.0, 210.0, None, "P")
            for p in range(1, 7):
                pdf.add_page()
                pdf.set_fill_color(240, 244, 250)
                pdf.rect(10, 10, 128, 190, style="DF")
                pdf.set_font("Helvetica", "B", 36)
                pdf.set_text_color(25, 35, 60)
                pdf.set_xy(10, 90)
                pdf.cell(128, 20, f"PAGE {p}", align="C")
            pdf.output(src_pdf)

            # Export A5 (2-up, 2 sheets = 4 PDF pages, Landscape A4)
            out_a5 = os.path.join(td, "booklet_a5.pdf")
            plan_a5 = export_booklet_pdf(
                src_pdf, out_a5, BookletConfig(booklet_format="A5", paper_name="A4", creep_mm=1.0, duplex_flip="short_edge")
            )
            self.assertEqual(plan_a5.physical_sheets, 2)
            self.assertEqual(plan_a5.output_pdf_pages, 4)
            n5, sz5 = get_pdf_page_info(out_a5)
            self.assertEqual(n5, 4)
            self.assertAlmostEqual(sz5[0][0], 297.0, delta=0.5)
            self.assertAlmostEqual(sz5[0][1], 210.0, delta=0.5)
            # Render sheet 1 front cleanly
            self.assertGreater(render_pdf_page(out_a5, 0, dpi=90).size[0], 700)

            # Export A6 (4-up, 2 spreads fit on 1 Portrait A4 sheet = 2 PDF pages!)
            out_a6 = os.path.join(td, "booklet_a6.pdf")
            plan_a6 = export_booklet_pdf(src_pdf, out_a6, BookletConfig(booklet_format="A6", paper_name="A4"))
            self.assertEqual(plan_a6.physical_sheets, 1)
            self.assertEqual(get_pdf_page_info(out_a6)[0], 2)

            # Export A7 (8-up, 2 spreads fit on 1 Landscape A4 sheet = 2 PDF pages!)
            out_a7 = os.path.join(td, "booklet_a7.pdf")
            plan_a7 = export_booklet_pdf(src_pdf, out_a7, BookletConfig(booklet_format="A7", paper_name="A4"))
            self.assertEqual(plan_a7.physical_sheets, 1)
            self.assertEqual(get_pdf_page_info(out_a7)[0], 2)

    def test_board_splitter_plan_overlap_symmetry_and_pdf_export(self):
        cfg = BoardSplitConfig(
            board_w_mm=420.0,
            board_h_mm=297.0,
            wrap_bleed_mm=10.0,
            page_size_name="A4 Dikey",
            margin_mm=8.0,
            overlap_mm=12.0,
            dpi=120,
        )
        plan = compute_board_tile_plan(cfg)
        self.assertGreaterEqual(plan.cols, 2)
        self.assertGreaterEqual(plan.rows, 2)
        self.assertAlmostEqual(plan.total_w_mm, 440.0)
        self.assertAlmostEqual(plan.total_h_mm, 317.0)

        # Every adjacent horizontal/vertical seam has identical overlap widths -> 0.00 mm crosshair alignment!
        by_rc = {(t.row, t.col): t for t in plan.tiles}
        for (r, c), t in by_rc.items():
            if t.has_right_join:
                nxt = by_rc[(r, c + 1)]
                self.assertAlmostEqual(t.ov_right_mm, nxt.ov_left_mm, places=4)
                self.assertGreaterEqual(t.ov_right_mm, 11.9)
            if t.has_bottom_join:
                below = by_rc[(r + 1, c)]
                self.assertAlmostEqual(t.ov_bottom_mm, below.ov_top_mm, places=4)
                self.assertGreaterEqual(t.ov_bottom_mm, 11.9)

        best_ori = choose_optimal_paper_orientation(cfg)
        self.assertIn(best_ori, ("A4 Dikey", "A4 Yatay"))

        with tempfile.TemporaryDirectory() as td:
            # Test image source export
            img_path = os.path.join(td, "board.png")
            im = Image.new("RGB", (840, 594), (35, 95, 70))
            ImageDraw.Draw(im).rectangle([40, 40, 800, 554], outline=(240, 200, 60), width=12)
            im.save(img_path)

            out_pdf = os.path.join(td, "board_tiled.pdf")
            res_plan = export_board_pdf(img_path, out_pdf, cfg)
            n_pg, sz = get_pdf_page_info(out_pdf)
            self.assertEqual(n_pg, len(res_plan.tiles))
            self.assertAlmostEqual(sz[0][0], 210.0, delta=0.5)

            # Test PDF source export too!
            src_board_pdf = os.path.join(td, "board_src.pdf")
            bp = create_pdf(420.0, 297.0, None, "P")
            bp.add_page()
            bp.image(img_path, x=0, y=0, w=420.0, h=297.0)
            bp.output(src_board_pdf)
            out_from_pdf = os.path.join(td, "board_from_pdf.pdf")
            export_board_pdf(src_board_pdf, out_from_pdf, cfg)
            self.assertEqual(get_pdf_page_info(out_from_pdf)[0], len(res_plan.tiles))

    def test_tts_json_mod_parser(self):
        sample_tts = {
            "SaveName": "MyPnPGame",
            "ObjectStates": [
                {
                    "Name": "Bag",
                    "Nickname": "Game Box",
                    "ContainedObjects": [
                        {
                            "Name": "DeckCustom",
                            "Nickname": "Hero Deck",
                            "CustomDeck": {
                                "1": {
                                    "FaceURL": "https://example.com/heroes_sheet.png",
                                    "BackURL": "https://example.com/back.png",
                                    "NumWidth": 10,
                                    "NumHeight": 7,
                                    "BackIsHidden": True,
                                    "UniqueBack": False,
                                }
                            },
                            "ContainedObjects": [
                                {"Name": "Card", "CardID": 100, "Nickname": "Knight"},
                                {"Name": "Card", "CardID": 100, "Nickname": "Knight"},
                                {"Name": "Card", "CardID": 101, "Nickname": "Fireball"},
                                {"Name": "Card", "CardID": 102, "Nickname": "Heal"},
                            ],
                        }
                    ],
                }
            ],
        }
        decks = parse_tts_json_data(sample_tts)
        self.assertEqual(len(decks), 1)
        d = decks[0]
        self.assertEqual(d.title, "Hero Deck")
        self.assertEqual((d.num_width, d.num_height), (10, 7))
        self.assertTrue(d.back_is_hidden)
        self.assertEqual(d.card_names, {0: "Knight", 1: "Fireball", 2: "Heal"})
        self.assertEqual(d.card_counts, {0: 2, 1: 1, 2: 1})
        self.assertEqual(format_decklist_txt(d), "2 Knight\n1 Fireball\n1 Heal")


class TestFaz3Features(unittest.TestCase):
    def test_new_box_templates_foamcore_and_3d_renderer(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Slipcase
            sc = build_slipcase_net(68.0, 94.0, 24.0, closed_bottom=True)
            self.assertIsNotNone(sc.get_face("front"))
            self.assertIsNotNone(sc.get_face("bottom"))
            sc_pdf = os.path.join(td, "slipcase.pdf")
            self.assertGreaterEqual(export_box_pdf([sc], {}, BoxExportConfig(dpi=120), sc_pdf), 1)

            # 2. Token Tray
            tr = build_token_tray_net(85.0, 85.0, 22.0)
            self.assertIsNotNone(tr.get_face("tray_center"))
            tr_svg = os.path.join(td, "tray.svg")
            export_box_svg(tr, {}, BoxExportConfig(dpi=120), tr_svg)
            self.assertTrue(os.path.isfile(tr_svg))

            # 3. Tabbed Deck Dividers (all 3 tab positions)
            for pos in ("left", "center", "right"):
                dv = build_deck_divider_net(66.0, 91.5, 26.0, 10.0, tab_pos=pos)
                self.assertIsNotNone(dv.get_face("divider_tab"))
                self.assertIsNotNone(dv.get_face("divider_body"))

            # 4. Foamcore Insert Cut-List Calculator
            fc = calculate_foamcore_insert(100.0, 140.0, 34.0, wall_thickness_mm=3.0, cols=2, rows=2, include_bottom=True)
            # bay_w = (100 - 3*3) / 2 = 45.5 mm; bay_l = (140 - 3*3) / 2 = 65.5 mm
            self.assertAlmostEqual(fc.bay_w_mm, 45.5, places=1)
            self.assertAlmostEqual(fc.bay_l_mm, 65.5, places=1)
            self.assertGreater(fc.total_area_cm2, 100.0)
            self.assertIn("Taban Plakası", fc.to_text())

            # 5. Pure-PIL 3D Folded Box Renderer
            art = os.path.join(td, "front_art.png")
            Image.new("RGB", (200, 280), (40, 130, 210)).save(art)
            cb_net = build_card_box_net(66.0, 91.5, 22.0)
            tex_map = build_face_texture_map(
                [cb_net], {"front": FaceStyle(image_path=art, text="DESTE")}, global_bg_hex="#222630"
            )
            for bt, dims in (
                ("card_box", {"W": 66, "H": 91.5, "D": 22}),
                ("lid_box", {"W": 100, "L": 140, "base_h": 34, "lid_h": 26, "clearance": 1.5, "thickness": 0.4}),
                ("slipcase", {"W": 68, "H": 94, "D": 24, "closed_bottom": 1.0}),
                ("token_tray", {"W": 85, "L": 85, "H": 22}),
                ("divider", {"W": 66, "H": 91.5, "tab_w": 26, "tab_h": 10, "tab_pos": "center"}),
            ):
                quads = build_box_3d_quads(bt, dims, lid_open_ratio=0.4)
                img3d = render_box_3d_image(quads, tex_map, 320, 260, yaw_deg=-35.0, pitch_deg=24.0)
                self.assertEqual(img3d.size, (320, 260))

    def test_token_hex_and_standee_pdf_engine(self):
        with tempfile.TemporaryDirectory() as td:
            f_img = os.path.join(td, "hero.png")
            b_img = os.path.join(td, "back.png")
            im = Image.new("RGB", (240, 240), (35, 110, 195))
            ImageDraw.Draw(im).ellipse([40, 40, 200, 200], fill=(240, 195, 50))
            im.save(f_img)
            Image.new("RGB", (240, 240), (140, 35, 70)).save(b_img)

            # Honeycomb packs more 25mm round tokens per A4 than square grid
            p_honey = compute_token_layout([TokenItem(f_img, qty=1)], TokenSheetConfig(kind="round", diameter_mm=25.0, pack_honeycomb=True))
            p_grid = compute_token_layout([TokenItem(f_img, qty=1)], TokenSheetConfig(kind="round", diameter_mm=25.0, pack_honeycomb=False))
            self.assertGreaterEqual(p_honey.slots_per_page, p_grid.slots_per_page)

            # 1. Double-sided Round Tokens PDF
            out_r = os.path.join(td, "round.pdf")
            plan_r = export_token_pdf(
                [TokenItem(f_img, qty=12, back_path=b_img)],
                out_r,
                TokenSheetConfig(kind="round", diameter_mm=25.0, dpi=150),
            )
            self.assertTrue(plan_r.has_backs)
            self.assertEqual(get_pdf_page_info(out_r)[0], 2)

            # 2. Hex Tiles (Flat-Top & Pointy-Top) PDF
            out_h = os.path.join(td, "hex.pdf")
            export_token_pdf(
                [TokenItem(f_img, qty=6)],
                out_h,
                TokenSheetConfig(kind="hex", diameter_mm=50.0, hex_orientation="flat", dpi=150),
            )
            self.assertEqual(get_pdf_page_info(out_h)[0], 1)

            # 3. Foldable Character Standees PDF
            out_s = os.path.join(td, "standees.pdf")
            export_token_pdf(
                [TokenItem(f_img, qty=4)],
                out_s,
                TokenSheetConfig(kind="standee", standee_w_mm=30.0, standee_h_mm=50.0, standee_base_tab_mm=10.0, dpi=150),
            )
            self.assertEqual(get_pdf_page_info(out_s)[0], 1)

    def test_csv_card_prototyper_roundtrip_and_batch_export(self):
        with tempfile.TemporaryDirectory() as td:
            cards = sample_cards()
            csv_path = os.path.join(td, "deck.csv")
            save_cards_csv(cards, csv_path)
            reloaded = load_cards_csv(csv_path)
            self.assertEqual(len(reloaded), len(cards))
            self.assertEqual(reloaded[0].name, "Ateş Topu")
            self.assertEqual(reloaded[0].qty, 3)

            # Render all 3 themes
            for th in ("classic", "minimal", "dark"):
                im = render_prototype_card(reloaded[0], PrototypeConfig(theme_mode=th, dpi=150))
                self.assertGreater(im.size[0], 300)
                self.assertGreater(im.size[1], 450)

            # Batch export PNGs + decklist.txt
            out_dir = os.path.join(td, "cards_out")
            files, deck_path, deck_txt = export_prototype_cards(reloaded, out_dir, PrototypeConfig(dpi=150))
            self.assertEqual(len(files), len(cards))
            self.assertTrue(os.path.isfile(deck_path))
            self.assertIn("3 Ateş Topu", deck_txt)

    def test_i18n_translations_and_settings_persistence(self):
        from core.i18n import get_lang, set_lang, tr

        orig = get_lang()
        try:
            set_lang("tr")
            self.assertEqual(tr("PDF oluştur"), "PDF oluştur")
            self.assertEqual(tr("Yazıcı Profili: 2"), "Yazıcı Profili: 2")

            set_lang("en")
            self.assertEqual(tr("PDF oluştur"), "Create PDF")
            self.assertEqual(tr("← Menü"), "← Home")
            self.assertEqual(tr("🔒 %100 Çevrimdışı • İnternet erişimi yoktur, verilerinizi toplamaz"), "🔒 100% Offline • No internet access, collects zero user data")
            self.assertEqual(tr("Yazıcı Profili: 2"), "Printer Profiles: 2")
            self.assertEqual(tr("Sayfa 2 / 5"), "Page 2 / 5")
            self.assertEqual(tr("4 yaprak"), "4 sheets")
            self.assertEqual(tr("A4 Dikey"), "A4 Portrait")
            # Already-English strings ending in 's.' must not be corrupted
            self.assertEqual(tr("All cards."), "All cards.")
        finally:
            set_lang(orig)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only WM_DROPFILES hook test")
    def test_win32_wm_dropfiles_in_mainloop_no_gil_crash(self):
        import subprocess

        script = r"""
import ctypes, os, struct, sys, tempfile, threading, time, tkinter as tk
from ctypes import wintypes
sys.path.insert(0, %r)
from core.dnd import enable_window_file_drop

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
u32 = ctypes.WinDLL('user32', use_last_error=True)
k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
k32.GlobalAlloc.restype = wintypes.HGLOBAL
k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
k32.GlobalLock.restype = ctypes.c_void_p
k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u32.PostMessageW.restype = wintypes.BOOL
u32.GetParent.argtypes = [wintypes.HWND]
u32.GetParent.restype = wintypes.HWND

def make_hdrop(paths):
    header = struct.pack('<IiiiI', 20, 10, 10, 0, 1)
    body = ('\0'.join(paths) + '\0\0').encode('utf-16le')
    data = header + body
    hmem = k32.GlobalAlloc(0x0042, len(data))
    ptr = k32.GlobalLock(hmem)
    ctypes.memmove(ptr, data, len(data))
    k32.GlobalUnlock(hmem)
    return hmem

root = tk.Tk()
root.geometry('200x150')
received = []
ok = enable_window_file_drop(root, lambda paths: (received.extend(paths), root.after(50, root.destroy())))
assert ok, 'enable_window_file_drop returned False'
root.update()
hwnd = u32.GetParent(root.winfo_id()) or root.winfo_id()
sample = os.path.join(tempfile.gettempdir(), 'pnp_drop_ğüşöç.png')

def poster():
    time.sleep(0.15)
    u32.PostMessageW(hwnd, 0x0233, make_hdrop([sample]), 0)

threading.Thread(target=poster, daemon=True).start()
root.after(2000, root.destroy)
root.mainloop()
assert received == [sample], f'Unexpected received paths: {received!r}'
print('DND_MAINLOOP_OK')
""" % (
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=f"DnD subprocess crashed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("DND_MAINLOOP_OK", proc.stdout)

    def test_proxy_card_rotation_90_gallery_and_pdf_export(self):
        import tkinter as tk
        from core.image_utils import rotate_image_cw
        from main import UltimatePnPApp

        # 1. Pure lossless clockwise rotation check (landscape 200x100: LEFT=RED, RIGHT=BLUE)
        src = Image.new("RGB", (200, 100), (30, 80, 230))
        ImageDraw.Draw(src).rectangle([0, 0, 99, 99], fill=(230, 30, 30))
        rot90 = rotate_image_cw(src, 90)
        self.assertEqual(rot90.size, (100, 200))
        # After 90° CW: old LEFT (red) becomes TOP, old RIGHT (blue) becomes BOTTOM!
        self.assertGreater(rot90.getpixel((50, 30))[0], 200)
        self.assertGreater(rot90.getpixel((50, 170))[2], 200)
        self.assertEqual(rotate_image_cw(rot90, 270).size, (200, 100))

        # 2. End-to-end ProxyMakerView gallery rotation + real exported PDF pixel verification
        root = tk.Tk()
        root.withdraw()
        try:
            app = UltimatePnPApp(root)
            proxy = app.open_module("proxy")
            root.update_idletasks()
            with tempfile.TemporaryDirectory() as td:
                card_path = os.path.join(td, "sideways.png")
                src.save(card_path)
                out_pdf = os.path.join(td, "rotated_cards.pdf")

                proxy.current_folder_files = [card_path]
                proxy.file_index = {"sideways": card_path}
                proxy._start_chunked_gallery_render([card_path])
                root.update_idletasks()

                self.assertIn("sideways", proxy.card_tiles)
                self.assertEqual(proxy.rotate_card("sideways", 90), 90)
                self.assertEqual(proxy.card_rotations.get("sideways"), 90)
                self.assertEqual(proxy.card_tiles["sideways"].rot_btn.cget("text"), "↻ 90°")

                proxy.output_path.set(out_pdf)
                proxy.selected_dpi.set(150)
                proxy.draw_cut_lines.set(False)
                proxy.islem_bitir = lambda *a, **k: None
                proxy.pdf_olustur_islem("1 sideways")

                self.assertTrue(os.path.isfile(out_pdf))
                rendered = render_pdf_page(out_pdf, 0, dpi=150)
                # Find non-white bounding box of the single centered card on A4
                w, h = rendered.size
                px = rendered.load()
                xs, ys = [], []
                for y in range(0, h, 4):
                    for x in range(0, w, 4):
                        r, g, b = px[x, y]
                        if r < 245 or g < 245 or b < 245:
                            xs.append(x)
                            ys.append(y)
                self.assertTrue(xs and ys)
                cx = (min(xs) + max(xs)) // 2
                y_top = min(ys) + (max(ys) - min(ys)) // 4
                y_bot = min(ys) + 3 * (max(ys) - min(ys)) // 4
                top_rgb = px[cx, y_top]
                bot_rgb = px[cx, y_bot]
                # Top quarter must be RED (old left half), bottom quarter must be BLUE (old right half)!
                self.assertGreater(top_rgb[0], 180)
                self.assertLess(top_rgb[2], 80)
                self.assertGreater(bot_rgb[2], 180)
                self.assertLess(bot_rgb[0], 80)

                proxy._reset_all_rotations()
                self.assertEqual(proxy.card_rotations, {})
                self.assertEqual(proxy.card_tiles["sideways"].rot_btn.cget("text"), "↻")
        finally:
            root.destroy()
            from core import widgets as _cw
            _cw._RR_CACHE.clear()


if __name__ == "__main__":
    unittest.main(verbosity=2)
