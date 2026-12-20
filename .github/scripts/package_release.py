"""Build GitHub Release assets (standalone EXE + self-bootstrapping BAT zip) and release notes."""

from __future__ import annotations

import os
import shutil
import sys
import zipfile


INCLUDE_ITEMS = [
    "assets",
    "core",
    "engine",
    "views",
    "tests",
    "main.py",
    "requirements.txt",
    "run_studio.bat",
    "README.md",
    "README.en.md",
    "Ultimate_PnP_Studio.spec",
]


def build_release_assets(tag: str, out_dir: str = "release_assets") -> None:
    os.makedirs(out_dir, exist_ok=True)

    exe_src = os.path.join("dist", "Ultimate_PnP_Studio.exe")
    if not os.path.isfile(exe_src):
        raise FileNotFoundError(f"Expected built EXE at {exe_src}")
    exe_dst = os.path.join(out_dir, f"Ultimate_PnP_Studio_{tag}_EXE.exe")
    shutil.copy2(exe_src, exe_dst)

    zip_dst = os.path.join(out_dir, f"Ultimate_PnP_Studio_{tag}_BAT.zip")
    with zipfile.ZipFile(zip_dst, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in INCLUDE_ITEMS:
            if os.path.isfile(item):
                zf.write(item, item)
            elif os.path.isdir(item):
                for dp, dn, fns in os.walk(item):
                    dn[:] = [d for d in dn if d != "__pycache__"]
                    for fn in fns:
                        if not fn.endswith((".pyc", ".pyo")):
                            fp = os.path.join(dp, fn)
                            zf.write(fp, fp)

    notes = f"""## Ultimate PnP Studio {tag} (9 Modül • TR / EN)

> 🔒 **%100 Çevrimdışı & Gizlilik / 100% Offline & Privacy-First:**
> Bu uygulamanın **internet erişimi yoktur** ve **hiçbir verinizi toplamaz** (telemetri, analiz veya bulut yüklemesi yoktur). Tüm dosyalarınız yalnızca kendi bilgisayarınızda işlenir.
> *This app has **no internet access** and **collects zero user data** — everything runs strictly locally on your computer.*

### Yenilikler / What's New ({tag})
- 🌐 **Uygulama İçi Canlı Dil Seçimi (`TR | EN`):** Ana Menü ve Üst Çubuk üzerinden Türkçe ve İngilizce arasında anlık geçiş (kalıcı ayar desteği).
- 📖 **Çift Dilli Dokümantasyon:** Türkçe (`README.md`) ve İngilizce (`README.en.md`) dil seçicili dokümantasyon.
- 🔒 **Çevrimdışı Gizlilik Güvencesi:** Ana Menü ve belgelerde açık gizlilik bildirimi.

### İndirme Seçenekleri / Download Variants

1. **`Ultimate_PnP_Studio_{tag}_EXE.exe`** — *Tek Dosya Kurulumsuz `.exe` Sürümü / Standalone Single-File `.exe`*
   - Python veya ek kurulum gerekmez; indirip doğrudan çift tıklayarak tamamen çevrimdışı çalıştırabilirsiniz.
   - *No Python or setup required — download and double-click to run 100% offline.*
2. **`Ultimate_PnP_Studio_{tag}_BAT.zip`** — *`.bat` ile Açılan Kaynak Sürümü / `.bat` Source Launcher*
   - ZIP'i bir klasöre çıkartıp `run_studio.bat` dosyasına çift tıklayın. İlk açılışta `.venv` ortamını ve paketleri otomatik kurar *(Python 3.10+)*; sonraki açılışlarda doğrudan sessizce başlar.
   - *Extract the ZIP and double-click `run_studio.bat` (auto-bootstraps `.venv` on first run; requires Python 3.10+).*

### Dahili 9 Modül / 9 Built-In Modules
- **Proxy Kart PDF Oluşturucu / Proxy Card PDF Maker:** Çift yüzlü ızgara + Gutterfold (yatay/dikey 180°), Mirror Bleed, kart çerçevesi, baskı parlaklık/gamma, yazıcı profili ve DPI preflight.
- **Kutu Tasarımcısı & İnteraktif 3D / Box Designer & 3D:** 5 parametrik şablon (*Card Box, Box with Lid, Slipcase, Token Tray, Deck Divider*), perspektif dokulu 3D önizleme ve Foamcore kesim listesi.
- **TTS Görsel Bölücü / TTS Image Splitter:** Piksel çizgi ayarı, 16× zoom, TTS `.json` mod okuyucu, çoklu sheet batch kuyruğu ve PDF sayfası içe aktarma.
- **PDF Kart & Görsel Çıkarıcı / PDF Card Extractor:** Kayıpsız gömülü görsel ripper (`_xN` adetli) + yüksek DPI ızgaralı kesici.
- **Kural Kitapçığı Düzenleyici / Booklet Maker:** Kayıpsız vektör A5 (2-up), A6 Cep (4-up), A7 Mini (8-up) Saddle-Stitch + creep telafisi.
- **Oyun Tahtası & Poster Bölücü / Board Splitter:** Fiziksel mm ölçek, mukavva sarma payı (Wrap Bleed), `0.00 mm` hizalı bindirme artıları ve canlı parça haritası.
- **Token, Hex Karo & Standee / Tokens, Hex & Standees:** 19–50 mm delgeç tokenlar, petek Hex dizilim ve katlanabilir ayaklı Standee'ler.
- **Hızlı CSV Kart Prototipleyici / CSV Card Prototyper:** Excel/UTF-8 CSV, 3 kart teması, 300 DPI PNG + adetlerle tek tık Proxy Maker aktarımı.
- **Duplex Kalibrasyon, PDF & Görsel→PDF / Calibration & PDF Tools:** Kalibrasyon test PDF'i, BackAlign, Ön+Arka Karıştır, Birleştir, Gri Tonlama ve **Görseller→PDF** (*A4/A5 + Görselin Kendi Boyutu Maks. A4*).
"""
    notes_path = os.path.join(out_dir, "notes.md")
    with open(notes_path, "w", encoding="utf-8") as f:
        f.write(notes.strip() + "\n")
    print(f"Packaged release {tag}: {exe_dst}, {zip_dst}, {notes_path}")


if __name__ == "__main__":
    tag_arg = os.environ.get("TAG_NAME") or (sys.argv[1] if len(sys.argv) > 1 else "v2.3")
    build_release_assets(tag_arg)
