# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

pdfium_datas, pdfium_bins, pdfium_hidden = collect_all('pypdfium2')
pdfium_raw_datas, pdfium_raw_bins, pdfium_raw_hidden = collect_all('pypdfium2_raw')

all_datas = [('assets/app_icon.ico', 'assets')] + pdfium_datas + pdfium_raw_datas
all_bins = pdfium_bins + pdfium_raw_bins
all_hidden = (
    [
        'PIL._tkinter_finder',
        'pypdf',
        'fpdf',
        'core.i18n',
        'views.home_hub',
        'views.proxy_maker',
        'views.box_designer',
        'views.image_splitter',
        'views.pdf_extractor',
        'views.booklet_maker',
        'views.board_splitter',
        'views.token_maker',
        'views.card_prototyper',
        'views.pdf_tools',
    ]
    + pdfium_hidden
    + pdfium_raw_hidden
)

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=all_bins,
    datas=all_datas,
    hiddenimports=all_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Ultimate_PnP_Studio',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app_icon.ico'],
)
