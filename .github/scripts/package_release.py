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

    notes = f"""## Ultimate PnP Studio {tag} (9 Modül)

İki farklı indirme seçeneği sunulmaktadır:

1. **`Ultimate_PnP_Studio_{tag}_EXE.exe`** — *Tek Dosya Kurulumsuz `.exe` Sürümü*
   - Python veya ek kurulum gerekmez; indirip doğrudan çift tıklayarak çalıştırabilirsiniz.
2. **`Ultimate_PnP_Studio_{tag}_BAT.zip`** — *`.bat` ile Açılan Kaynak Sürümü*
   - ZIP'i bir klasöre çıkartıp `run_studio.bat` dosyasına çift tıklayın.
   - İlk açılışta `.venv` sanal ortamını ve gerekli paketleri otomatik kurar *(Python 3.10+ gerektirir)*; sonraki açılışlarda doğrudan sessizce başlar.

### Dahili 9 Modül
- **Proxy Kart PDF Oluşturucu:** Çift yüzlü ızgara + Gutterfold (yatay/dikey 180°), Mirror Bleed, kart çerçevesi, baskı parlaklık/gamma, yazıcı profili ve DPI preflight.
- **Kutu Tasarımcısı & İnteraktif 3D:** 5 parametrik şablon (*Card Box, Box with Lid, Slipcase, Token Tepsisi, Kart Ayırıcı*), perspektif dokulu 3D önizleme ve Foamcore kesim listesi.
- **TTS Görsel Bölücü:** Piksel çizgi ayarı, 16× zoom, TTS `.json` mod okuyucu, çoklu sheet batch kuyruğu ve PDF sayfası içe aktarma.
- **PDF Kart & Görsel Çıkarıcı:** Kayıpsız gömülü görsel ripper (`_xN` adetli) + yüksek DPI ızgaralı kesici.
- **Kural Kitapçığı Düzenleyici (Booklet):** Kayıpsız vektör A5 (2-up), A6 Cep (4-up), A7 Mini (8-up) Saddle-Stitch + creep telafisi.
- **Oyun Tahtası & Poster Bölücü:** Fiziksel mm ölçek, mukavva sarma payı (Wrap Bleed), `0.00 mm` hizalı bindirme artıları ve canlı parça haritası.
- **Token, Hex Karo & Standee Hazırlayıcı:** 19–50 mm delgeç tokenlar, petek Hex dizilim ve katlanabilir ayaklı Standee'ler.
- **Hızlı CSV Kart Prototipleyici:** Excel/UTF-8 CSV, 3 kart teması, 300 DPI PNG + adetlerle tek tık Proxy Maker aktarımı.
- **Duplex Kalibrasyon, PDF & Görsel→PDF:** Kalibrasyon test PDF'i, BackAlign, Ön+Arka Karıştır, Birleştir, Gri Tonlama ve **Görseller→PDF** (*A4/A5 + Görselin Kendi Boyutu Maks. A4*).
"""
    notes_path = os.path.join(out_dir, "notes.md")
    with open(notes_path, "w", encoding="utf-8") as f:
        f.write(notes.strip() + "\n")
    print(f"Packaged release {tag}: {exe_dst}, {zip_dst}, {notes_path}")


if __name__ == "__main__":
    tag_arg = os.environ.get("TAG_NAME") or (sys.argv[1] if len(sys.argv) > 1 else "v2.2")
    build_release_assets(tag_arg)
