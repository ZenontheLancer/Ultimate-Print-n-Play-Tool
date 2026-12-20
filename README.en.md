<p align="right">
  🌐 <b>Language / Dil:</b> <a href="README.md">Türkçe</a> | <b>English</b>
</p>

# Ultimate PnP Studio

**Ultimate PnP Studio** (v2.3) is an **all-in-one, 9-module desktop Print & Play (PnP) production suite** built for tabletop gamers and board game designers.

Built with Python + Tkinter + Pillow + `fpdf2` + `pypdf` + `pypdfium2`, it delivers crisp print precision, low RAM footprint, and a **built-in live Turkish / English (`TR | EN`) language switcher** without heavy web engines.

> 🔒 **100% Offline & Privacy-First Guarantee**
> **Ultimate PnP Studio has no internet access and collects zero user data.**
> It never connects to any external server and contains no telemetry, analytics, ads, or cloud uploads. All your card artwork, PDFs, box templates, and printer calibration profiles are processed and stored strictly locally on your computer.
> *(Note: Only the first-time bootstrap of the `.bat` source package downloads Python dependencies via `pip`; the application itself and the standalone `.exe` release run 100% offline.)*

---

## Core Highlights

- **🌐 Live Language Switcher (`TR | EN`):** Switch between Turkish and English instantly from the Home Hub or TopBar; your preference persists automatically.
- **🔒 Strictly Local & Offline:** Zero network calls, zero telemetry, zero data collection.
- **🖱️ Native Windows Drag & Drop:** Drop card images, folders, PDFs, `.txt` decklists, TTS `.json` saves, or `.csv` files directly onto the window.
- **🔗 Seamless Cross-Module Handoffs:** Flow smoothly from TTS Splitter / PDF Extractor / CSV Prototyper → Proxy Card Maker → Box Designer & synced Duplex Calibration profiles.

---

## 9 Built-In Modules

| # | Module | Key Features |
|---|---|---|
| 1 | **Proxy Card PDF Maker** | Duplex grid or **Gutterfold (Fold & Glue — horizontal / vertical 180°)** layouts, **Mirror / Clone Bleed**, card borders, rounded corners, print brightness/gamma compensation, saved printer profiles, `200 DPI` low-resolution preflight warning, and smart clipped cut lines on partial pages. |
| 2 | **Box Designer & Interactive 3D** | **5 parametric templates:** *Card Box*, *Box with Lid*, *Slipcase Sleeve*, *Foldable Token Tray*, and *Tabbed Deck Divider*. Hover-to-highlight dimension arrows, deck thickness calculator, per-face artwork & spine text, **interactive perspective-mapped 3D folded preview**, **Foamcore / chipboard insert cut-list**, and single or multi-page poster PDF • SVG • PNG export. |
| 3 | **TTS Raw Image Splitter** | Split Tabletop Simulator raw card sheets by rows/columns with 16× crisp zoom, 1px arrow-key cut-line nudging, per-cell custom naming, automatic empty-slot skip, **TTS `.json` mod/save parser**, **multi-sheet batch queue**, **PDF page import**, and 1-click handoff to Proxy Maker. |
| 4 | **PDF Card & Image Extractor** | **Lossless embedded image ripper** (`_xN` usage count + deduplication) from existing PnP PDFs, or high-DPI movable grid card slicer (ideal for converting Letter PnP PDFs to A4). |
| 5 | **Rulebook Booklet Maker** | Convert sequential PDFs into **lossless vector** **A5 (2-up)**, **A6 Pocket (4-up)**, or **A7 Mini (8-up)** saddle-stitch booklets with creep compensation, back-cover padding, short/long-edge 180° auto-rotation, and live front/back sheet preview. |
| 6 | **Board & Poster Splitter** | Tile large board game maps or PDF boards at exact physical **mm/cm** scale across equal A4/A3 sheets with **chipboard Wrap Bleed**, `0.00 mm` aligned registration crosshairs (`+`), and a clickable live tile map. |
| 7 | **Token, Hex & Standee Maker** | Punch-sized round tokens (`19 / 25 / 32 / 38 / 50 mm`) with tight honeycomb packing, Flat/Pointy-Top honeycomb Hex tiles, auto-mirrored 180° foldable Standees with base tabs, and duplex printer profile sync. |
| 8 | **CSV Card Prototyper** | Generate 300 DPI playtest or translated card PNGs + `decklist.txt` from Excel (`;`) or standard (`,`) CSV files or the inline card editor (3 themes) with **1-click Proxy Maker handoff preserving copy counts**. |
| 9 | **Duplex Calibration, PDF & Images→PDF** | 2-page precision `100 mm` frame & `±15 mm` ruler **Duplex Calibration Test PDF**, persistent printer profiles, lossless external PDF X/Y shift (**BackAlign**), Front+Back **Interleave**, Merge, Rotate/Delete/Extract, Ink-Saving Grayscale Playtest PDF, and **Images → PDF** (`A4/A5` portrait/landscape + *Native Image Size capped to Max A4*). |

---

## Installation & Usage

### 1. Pre-built Downloads (GitHub Releases)
Two release variants are published under GitHub **Releases**:
- **`Ultimate_PnP_Studio_vX.X_EXE.exe` (Standalone Single-File `.exe`):** No Python or installation required — download and double-click to run 100% offline.
- **`Ultimate_PnP_Studio_vX.X_BAT.zip` (`.bat` Source Launcher):** Extract the ZIP to a folder and double-click `run_studio.bat`. On first launch it automatically sets up `.venv` and installs requirements *(requires Python 3.10+)*; subsequent launches start cleanly in the background.

### 2. Run from Source (Python 3.10+)

```powershell
git clone https://github.com/ZenontheLancer/Ultimate-Print-n-Play-Tool.git
cd Ultimate-Print-n-Play-Tool

python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

python main.py
```

### 3. Run Automated Test Suite

```powershell
.\.venv\Scripts\python.exe tests\test_engines.py
```

### 4. Build Standalone `.exe` (PyInstaller)

```powershell
pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm Ultimate_PnP_Studio.spec
```
Output is created at `dist/Ultimate_PnP_Studio.exe`.

---

## Project Structure

```text
UltimatePnPStudio/
├── main.py                     # Main window shell, 9-module topbar, language switcher & Windows Drag & Drop
├── core/                       # Theme, custom widgets, TR/EN i18n engine, settings/profiles, image & PDF helpers
├── engine/                     # Box (2D/3D/Foamcore), TTS splitter/JSON, PDF extractor/tools, booklet, board, token, CSV prototyper
├── views/                      # Home Launcher Hub (3×3) and all 9 interactive studio modules
├── assets/                     # Application icon
├── tests/                      # Automated engine + GUI + TR/EN i18n test suite
├── README.md                   # Turkish documentation
├── README.en.md                # English documentation
├── requirements.txt
├── run_studio.bat
└── Ultimate_PnP_Studio.spec
```
