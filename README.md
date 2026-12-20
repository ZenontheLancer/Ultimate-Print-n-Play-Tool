<p align="right">
  🌐 <b>Dil / Language:</b> <b>Türkçe</b> | <a href="README.en.md">English</a>
</p>

# Ultimate PnP Studio

**Ultimate PnP Studio** (v2.3), masaüstü oyun tutkunları ve Print & Play (PnP) tasarımcıları için geliştirilmiş **9 modüllü, tek çatı altında hepsi-bir-arada** bir masaüstü Print & Play stüdyosudur.

Harici ağır motorlara ihtiyaç duymadan Python + Tkinter + Pillow + `fpdf2` + `pypdf` + `pypdfium2` ile düşük bellek tüketimi, yüksek baskı hassasiyeti ve **dahili Türkçe / İngilizce (`TR | EN`) anlık dil seçimi** ile çalışır.

> 🔒 **%100 Çevrimdışı & Gizlilik Garantisi**
> **Ultimate PnP Studio'nun internet erişimi yoktur ve hiçbir verinizi toplamaz.**
> Uygulama arka planda harici bir sunucuya bağlanmaz; telemetri, analiz, reklam veya bulut yüklemesi kesinlikle içermez. Tüm kart görselleriniz, PDF'leriniz, kutu projeleriniz ve yazıcı profilleriniz yalnızca kendi bilgisayarınızda yerel olarak işlenir.
> *(Not: Yalnızca `.bat` kaynak sürümünün ilk kurulumunda Python paketleri için `pip` bağlantısı kullanılır; uygulama ve tek dosya `.exe` sürümü tamamen çevrimdışı çalışır.)*

---

## Öne Çıkan Genel Özellikler

- **🌐 Canlı Dil Seçimi (`TR | EN`):** Ana Menü ve Üst Çubuk üzerinden Türkçe ve İngilizce arasında tek tıkla anında geçiş yapabilirsiniz; tercihiniz kalıcı olarak kaydedilir.
- **🔒 Tamamen Yerel & Çevrimdışı:** İnternet bağlantısı gerekmez, sıfır veri toplama.
- **🖱️ Evrensel Sürükle-Bırak:** Görselleri, klasörleri, PDF'leri, `.txt` deste listelerini, TTS `.json` kayıtlarını ve `.csv` tablolarını doğrudan pencereye bırakabilirsiniz.
- **🔗 Modüller Arası Tek Tık Aktarım:** TTS Bölücü / PDF Çıkarıcı / CSV Prototipleyici → Proxy Maker → Kutu Tasarımcısı ve Duplex Kalibrasyon profilleri arasında kesintisiz veri akışı.

---

## 9 Dahili Modül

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

---

## Kurulum ve Çalıştırma

### 1. Hazır Sürüm İndirme (GitHub Releases)
GitHub **Releases** bölümünde iki hazır paket sunulur:
- **`Ultimate_PnP_Studio_vX.X_EXE.exe` (Tek Dosya `.exe`):** Python veya kurulum gerektirmez; indirip doğrudan çift tıklayarak tamamen çevrimdışı çalıştırabilirsiniz.
- **`Ultimate_PnP_Studio_vX.X_BAT.zip` (`.bat` ile Açılan Kaynak Sürümü):** ZIP'i klasöre çıkartıp `run_studio.bat` dosyasına çift tıklayın. İlk açılışta `.venv` ortamını ve bağımlılıkları otomatik kurar *(Python 3.10+ gerektirir)*; sonraki açılışlarda doğrudan sessizce başlar.

### 2. Kaynak Koddan Manuel Çalıştırma (Python 3.10+)

```powershell
git clone https://github.com/ZenontheLancer/Ultimate-Print-n-Play-Tool.git
cd Ultimate-Print-n-Play-Tool

python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

python main.py
```

### 3. Otomatik Testleri Çalıştırma

```powershell
.\.venv\Scripts\python.exe tests\test_engines.py
```

### 4. Tek Dosya `.exe` Derleme (PyInstaller)

```powershell
pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm Ultimate_PnP_Studio.spec
```
Çıktı `dist/Ultimate_PnP_Studio.exe` konumunda oluşturulur.

---

## Proje Yapısı

```text
UltimatePnPStudio/
├── main.py                     # Ana pencere, 9 modül navigasyonu, dil seçici ve Windows Sürükle-Bırak
├── core/                       # Tema, özel widget'lar, TR/EN i18n motoru, ayarlar/profiller, görsel & PDF yardımcıları
├── engine/                     # Kutu (2D/3D/Foamcore), TTS bölücü/JSON, PDF çıkarıcı/araçları, kitapçık, tahta, token, CSV prototip
├── views/                      # Ana Menü (3×3) ve 9 etkileşimli stüdyo modülü
├── assets/                     # Uygulama ikonu
├── tests/                      # Otomatik motor + GUI + TR/EN dil geçiş testleri
├── README.md                   # Türkçe dokümantasyon
├── README.en.md                # English documentation
├── requirements.txt
├── run_studio.bat
└── Ultimate_PnP_Studio.spec
```
