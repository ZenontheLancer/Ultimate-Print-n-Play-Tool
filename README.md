# Ultimate PnP Studio (v2.3)

**All-in-One 9-Module Print & Play Desktop Suite • Hepsi-Bir-Arada 9 Modüllü Print & Play Masaüstü Stüdyosu**

> 🔒 **%100 Çevrimdışı / 100% Offline:** İnternet erişimi yoktur, verilerinizi toplamaz • *No internet access, collects zero user data.*  
> 🌐 **Dil Seçimi / Language:** Aşağıdan **Türkçe** veya **English** bölümüne tıklayarak ana sayfadan ayrılmadan dili açıp kapatabilirsiniz *(veya [README.en.md](README.en.md))*.

---

<details open>
<summary><b>🇹🇷 Türkçe — Aç / Kapat</b></summary>

<br>

**Ultimate PnP Studio** (v2.3), masaüstü oyun tutkunları ve Print & Play (PnP) tasarımcıları için geliştirilmiş **9 modüllü, tek çatı altında hepsi-bir-arada** bir masaüstü Print & Play stüdyosudur.

Harici ağır motorlara ihtiyaç duymadan Python + Tkinter + Pillow + `fpdf2` + `pypdf` + `pypdfium2` ile düşük bellek tüketimi, yüksek baskı hassasiyeti ve **dahili Türkçe / İngilizce (`TR | EN`) anlık dil seçimi** ile çalışır.

> 🔒 **%100 Çevrimdışı & Gizlilik Garantisi**  
> **Ultimate PnP Studio'nun internet erişimi yoktur ve hiçbir verinizi toplamaz.**  
> Uygulama arka planda harici bir sunucuya bağlanmaz; telemetri, analiz, reklam veya bulut yüklemesi kesinlikle içermez. Tüm kart görselleriniz, PDF'leriniz, kutu projeleriniz ve yazıcı profilleriniz yalnızca kendi bilgisayarınızda yerel olarak işlenir.  
> *(Not: Yalnızca `.bat` kaynak sürümünün ilk kurulumunda Python paketleri için `pip` bağlantısı kullanılır; uygulama ve tek dosya `.exe` sürümü tamamen çevrimdışı çalışır.)*

### Öne Çıkan Genel Özellikler

- **🌐 Canlı Dil Seçimi (`TR | EN`):** Ana Menü ve Üst Çubuk üzerinden Türkçe ve İngilizce arasında tek tıkla anında geçiş yapabilirsiniz; tercihiniz kalıcı olarak kaydedilir.
- **🔒 Tamamen Yerel & Çevrimdışı:** İnternet bağlantısı gerekmez, sıfır veri toplama.
- **🖱️ Evrensel Sürükle-Bırak:** Görselleri, klasörleri, PDF'leri, `.txt` deste listelerini, TTS `.json` kayıtlarını ve `.csv` tablolarını doğrudan pencereye bırakabilirsiniz.
- **🔗 Modüller Arası Tek Tık Aktarım:** TTS Bölücü / PDF Çıkarıcı / CSV Prototipleyici → Proxy Maker → Kutu Tasarımcısı ve Duplex Kalibrasyon profilleri arasında kesintisiz veri akışı.

### 9 Dahili Modül

| # | Modül | Öne Çıkan Özellikler |
|---|---|---|
| 1 | **Proxy Kart PDF Oluşturucu** | Çift yüzlü ızgara veya **Gutterfold (Katla-Yapıştır — yatay/dikey 180°)** baskı, **Mirror / Clone Bleed**, kart çerçevesi, köşe yuvarlama, baskı parlaklık/gamma telafisi, kayıtlı yazıcı profili, `200 DPI` preflight uyarısı, kısmi sayfalarda akıllı kırpılan kesim çizgileri. |
| 2 | **Kutu Tasarımcısı & İnteraktif 3D** | **5 parametrik şablon:** *Card Box*, *Box with Lid*, *Slipcase / Kayar Kılıf*, *Katlanabilir Token Tepsisi*, *Kulakçıklı Kart Ayırıcı*. Canlı ölçü ok vurgusu, deste kalınlığı hesaplayıcı, her yüzeye görsel/yazı, **interaktif perspektif dokulu 3D önizleme**, **Foamcore / mukavva kesim listesi**, tek/çoklu poster PDF • SVG • PNG dışa aktarımı. |
| 3 | **TTS Görsel Bölücü** | Tabletop Simulator raw sheet'leri satır/sütunlara bölme, 16× keskin zoom, ok tuşlarıyla piksel bazlı çizgi ayarı, hücre bazlı isimlendirme, boş slot algılama, **TTS `.json` mod/save okuyucu**, **çoklu sheet batch kuyruğu**, **PDF sayfası içe aktarma** ve tek tıkla Proxy Maker aktarımı. |
| 4 | **PDF Kart & Görsel Çıkarıcı** | Mevcut PnP PDF'lerinden **kayıpsız gömülü görsel ayıklama** (`_xN` kullanım adedi + tekilleştirme) veya yüksek DPI hareketli kesim ızgarasıyla PDF sayfalarından kart bölme. |
| 5 | **Kural Kitapçığı Düzenleyici (Booklet)** | Normal sıralı PDF'leri **vektör kalitesini bozmadan** **A5 (2-up)**, **A6 Cep (4-up)** veya **A7 Mini (8-up)** zımbalı Saddle-Stitch kitapçığa dönüştürme; creep telafisi, arka kapağı son sayfada tutma, kısa/uzun kenar 180° döndürme ve canlı ön/arka yaprak önizleme. |
| 6 | **Oyun Tahtası & Poster Bölücü** | Büyük oyun tahtası görsellerini veya PDF haritalarını fiziksel **mm/cm** ölçeğinde eşit A4/A3 parçalarına bölme, **mukavva sarma payı (Wrap Bleed)**, karşılıklı `0.00 mm` hizalı bindirme artıları (`+`) ve tıklanabilir canlı parça haritası. |
| 7 | **Token, Hex Karo & Standee Hazırlayıcı** | `19 / 25 / 32 / 38 / 50 mm` delgeç preset'li yuvarlak tokenlar (sıkı petek dizilim), Flat/Pointy-Top petek Hex karolar, otomatik üstten aynalı katlanabilir Standee'ler ve çift yüzlü yazıcı profili uyumu. |
| 8 | **Hızlı CSV Kart Prototipleyici** | Excel (`;`) veya standart (`,`) CSV dosyalarından ya da yerleşik editörden 300 DPI prototip/çeviri kart PNG'leri + `decklist.txt` üretimi (3 kart teması) ve **adetlerle tek tıkla Proxy Maker aktarımı**. |
| 9 | **Duplex Kalibrasyon, PDF & Görsel→PDF** | 2 sayfalık `100 mm` ölçek çerçeveli ve `±15 mm` cetvelli **Duplex Kalibrasyon Test PDF'i**, kalıcı yazıcı profilleri, kayıpsız dış PDF X/Y hizalama (**BackAlign**), Ön+Arka Karıştır (**Interleave**), PDF Birleştir, Döndür/Sil/Ayır, Gri Tonlama Playtest PDF ve **Görseller → PDF** (`A4/A5` yatay-dikey + *Görselin Kendi Boyutu — Maks. A4*). |

### Kurulum ve Çalıştırma

#### 1. Hazır Sürüm İndirme (GitHub Releases)
GitHub **Releases** bölümünde iki hazır paket sunulur:
- **`Ultimate_PnP_Studio_vX.X_EXE.exe` (Tek Dosya `.exe`):** Python veya kurulum gerektirmez; indirip doğrudan çift tıklayarak tamamen çevrimdışı çalıştırabilirsiniz.
- **`Ultimate_PnP_Studio_vX.X_BAT.zip` (`.bat` ile Açılan Kaynak Sürümü):** ZIP'i klasöre çıkartıp `run_studio.bat` dosyasına çift tıklayın. İlk açılışta `.venv` ortamını ve bağımlılıkları otomatik kurar *(Python 3.10+ gerektirir)*; sonraki açılışlarda doğrudan sessizce başlar.

#### 2. Kaynak Koddan Manuel Çalıştırma (Python 3.10+)

```powershell
git clone https://github.com/ZenontheLancer/Ultimate-Print-n-Play-Tool.git
cd Ultimate-Print-n-Play-Tool

python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

python main.py
```

#### 3. Otomatik Testler ve `.exe` Derleme

```powershell
# 28 otomatik motor + GUI + TR/EN testi
.\.venv\Scripts\python.exe tests\test_engines.py

# Tek dosya .exe derleme (PyInstaller)
pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm Ultimate_PnP_Studio.spec
```

#### Proje Yapısı

```text
UltimatePnPStudio/
├── main.py                     # Ana pencere, 9 modül navigasyonu, dil seçici ve Windows Sürükle-Bırak
├── core/                       # Tema, özel widget'lar, TR/EN i18n motoru, ayarlar/profiller, görsel & PDF yardımcıları
├── engine/                     # Kutu (2D/3D/Foamcore), TTS bölücü/JSON, PDF çıkarıcı/araçları, kitapçık, tahta, token, CSV prototip
├── views/                      # Ana Menü (3×3) ve 9 etkileşimli stüdyo modülü
├── assets/                     # Uygulama ikonu
├── tests/                      # Otomatik motor + GUI + TR/EN dil geçiş testleri
├── README.md                   # Çift dilli (TR / EN) ana dokümantasyon
├── README.en.md                # Tam sayfa İngilizce dokümantasyon
├── requirements.txt
├── run_studio.bat
└── Ultimate_PnP_Studio.spec
```

</details>

<details>
<summary><b>🇬🇧 English — Click to Expand / Collapse</b></summary>

<br>

**Ultimate PnP Studio** (v2.3) is an **all-in-one, 9-module desktop Print & Play (PnP) production suite** built for tabletop gamers and board game designers.

Built with Python + Tkinter + Pillow + `fpdf2` + `pypdf` + `pypdfium2`, it delivers crisp print precision, low RAM footprint, and a **built-in live Turkish / English (`TR | EN`) language switcher** without heavy web engines.

> 🔒 **100% Offline & Privacy-First Guarantee**  
> **Ultimate PnP Studio has no internet access and collects zero user data.**  
> It never connects to any external server and contains no telemetry, analytics, ads, or cloud uploads. All your card artwork, PDFs, box templates, and printer calibration profiles are processed and stored strictly locally on your computer.  
> *(Note: Only the first-time bootstrap of the `.bat` source package downloads Python dependencies via `pip`; the application itself and the standalone `.exe` release run 100% offline.)*

### Core Highlights

- **🌐 Live Language Switcher (`TR | EN`):** Switch between Turkish and English instantly from the Home Hub or TopBar; your preference persists automatically.
- **🔒 Strictly Local & Offline:** Zero network calls, zero telemetry, zero data collection.
- **🖱️ Native Windows Drag & Drop:** Drop card images, folders, PDFs, `.txt` decklists, TTS `.json` saves, or `.csv` files directly onto the window.
- **🔗 Seamless Cross-Module Handoffs:** Flow smoothly from TTS Splitter / PDF Extractor / CSV Prototyper → Proxy Card Maker → Box Designer & synced Duplex Calibration profiles.

### 9 Built-In Modules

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

### Installation & Usage

#### 1. Pre-built Downloads (GitHub Releases)
Two release variants are published under GitHub **Releases**:
- **`Ultimate_PnP_Studio_vX.X_EXE.exe` (Standalone Single-File `.exe`):** No Python or installation required — download and double-click to run 100% offline.
- **`Ultimate_PnP_Studio_vX.X_BAT.zip` (`.bat` Source Launcher):** Extract the ZIP to a folder and double-click `run_studio.bat`. On first launch it automatically sets up `.venv` and installs requirements *(requires Python 3.10+)*; subsequent launches start cleanly in the background.

#### 2. Run from Source (Python 3.10+)

```powershell
git clone https://github.com/ZenontheLancer/Ultimate-Print-n-Play-Tool.git
cd Ultimate-Print-n-Play-Tool

python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

python main.py
```

#### 3. Automated Tests & Standalone `.exe` Build

```powershell
# Run 28 automated engine + GUI + TR/EN tests
.\.venv\Scripts\python.exe tests\test_engines.py

# Build standalone single-file .exe (PyInstaller)
pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm Ultimate_PnP_Studio.spec
```

#### Project Structure

```text
UltimatePnPStudio/
├── main.py                     # Main window shell, 9-module topbar, language switcher & Windows Drag & Drop
├── core/                       # Theme, custom widgets, TR/EN i18n engine, settings/profiles, image & PDF helpers
├── engine/                     # Box (2D/3D/Foamcore), TTS splitter/JSON, PDF extractor/tools, booklet, board, token, CSV prototyper
├── views/                      # Home Launcher Hub (3×3) and all 9 interactive studio modules
├── assets/                     # Application icon
├── tests/                      # Automated engine + GUI + TR/EN i18n test suite
├── README.md                   # Bilingual (TR / EN) interactive homepage README
├── README.en.md                # Standalone English documentation
├── requirements.txt
├── run_studio.bat
└── Ultimate_PnP_Studio.spec
```

</details>
