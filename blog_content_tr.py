"""Turkish blog posts, served at /tr/blog/<slug>.

Written for Turkish readers from the English posts in ``blog_content.py``
(``english`` names that post), one or two at a time: a large batch of
translations at once is what search engines treat as scaled content. Adding a
post = append a dict to ``POSTS_TR``. A Turkish slug must not equal any English one.

Language: the formal academic Turkish of the catalogue and the reels. Noun-phrase
titles in sentence case, aorist and passive sentences, "3 boyutlu model" / "3D model",
"karekod". No "-yor", no "siz" address or commands, no slogans or stories. "3B" only
as the name of PowerPoint's own menu. Questions only as FAQ headings.
"""
from __future__ import annotations

POSTS_TR: list[dict] = [
    {
        "slug": "step-dosyasi-nasil-acilir",
        "english": "open-step-stp-file-online",
        "title": "STEP (STP) dosyası açma ve paylaşma",
        "description": "STEP dosyası nasıl açılır? Ücretsiz programlar, AutoCAD ile açma, telefonda görüntüleme, karekodla paylaşım ve sık karşılaşılan sorunların çözümü.",
        "date": "2026-12-31",
        "author": "AcademicAR",
        "tags": ["STEP", "CAD", "3D görüntüleyici"],
        "persona": "Mühendisler ve öğrenciler için",
        "read_minutes": 5,
        "body": """![Yarısı kesin yüzeylerle, yarısı üçgen ağla gösterilen vana montajı kesiti](/static/images/blog/covers/open-step-stp-file-online.webp)

STEP, farklı CAD programları arasında 3 boyutlu model aktarımı için kullanılan ortak dosya
formatıdır. `.step` ve `.stp` uzantıları aynı formatı gösterir. Windows ve macOS bu dosyaları
ek program olmadan görüntülemez.

**Özet:** Bilgisayarda ücretsiz görüntüleme ve düzenleme için **FreeCAD**, kurulumsuz
görüntüleme için tarayıcıda çalışan **Autodesk Viewer** kullanılabilir. Telefonda gösterim ve
bağlantıyla paylaşım için dosyanın GLB formatına dönüştürülmesi gerekir.

## STEP formatının yapısı

STEP adı, *Standard for the Exchange of Product model data* ifadesinin kısaltmasıdır. Format,
ISO 10303 standardıyla tanımlanır ve SolidWorks, CATIA, Inventor, Fusion gibi programlar
arasında ortak aktarım dosyası olarak kullanılır.

STL gibi formatlar modeli küçük üçgenlerle temsil eder. STEP ise yüzeyleri, kenarları ve
katıları matematiksel olarak tanımlar. Bu nedenle bir deliğin çapı doğrudan ölçülebilir ve
sonradan düzenlenebilir. Çok parçalı montajlarda parça adları, konumlar ve çoğu durumda
renkler de dosyada yer alır.

Tarayıcılar ve telefonlar matematiksel yüzeyleri doğrudan görüntüleyemez. Görüntüleme için
modelin önce üçgen ağa dönüştürülmesi gerekir.

![STEP dosyasındaki kesin yüzeylerin üçgen ağa dönüştürülmesi](/static/images/blog/tr/step-yuzey-ve-ucgen.svg)

## Kullanım amacına göre program seçimi

| Amaç | Program | Ortam |
|---|---|---|
| Ölçüm ve düzenleme | **FreeCAD** (ücretsiz), SolidWorks, Inventor, Fusion | Bilgisayar |
| Kurulumsuz görüntüleme | **Autodesk Viewer** (ücretsiz hesap gerekir) | Bilgisayar tarayıcısı |
| AutoCAD çizimine aktarma | `IMPORT` komutu | Windows ve macOS |
| Telefonda ve AR ile gösterim | AcademicAR gibi çevrimiçi görüntüleyiciler | Tarayıcı, iPhone ve Android |

Bireysel inceleme için ilk iki seçenek yeterlidir. Jüri, müşteri veya CAD programı bulunmayan
ekip üyeleriyle paylaşımda çevrimiçi görüntüleyici tercih edilir.

### AutoCAD ile STEP dosyası açma

STEP dosyası AutoCAD'e “Aç” penceresinden değil, `IMPORT` komutuyla aktarılır. Komut satırına
`IMPORT` yazılır, dosya türü olarak STEP seçilir ve parçalar çizime 3 boyutlu katı olarak
eklenir.

## Dosya başlığının incelenmesi

STEP düz metin tabanlı bir formattır. Açılmayan veya kaynağı bilinmeyen bir dosyanın ilk
satırları Not Defteri ile incelenebilir. Bu yazı için hazırlanan örnek rulman yatağının dosya
başlığı aşağıdadır:

```text
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('Open CASCADE Model'),'2;1');
FILE_NAME('Open CASCADE Shape Model','2026-12-31T09:17:26',('Author'),(
    'Open CASCADE'),'Open CASCADE STEP processor 7.9','Open CASCADE 7.9'
  ,'Unknown');
FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));
ENDSEC;
```

- `ISO-10303-21`: Geçerli bir STEP dosyasının ilk satırı. Bu satır yoksa dosya bozuktur veya
  uzantısı hatalıdır.
- `FILE_NAME`: Dosyayı oluşturan program. Renk ve ölçü sorunlarında kaynağın belirlenmesini
  sağlar.
- `FILE_SCHEMA`: STEP türü. `CONFIG_CONTROL_DESIGN` AP203, `AUTOMOTIVE_DESIGN` AP214,
  `AP242...` ise AP242 türünü gösterir. AP203 dosyalarında renk bilgisi bulunmayabilir. AP214
  renkleri, AP242 ayrıca tolerans gibi üretim bilgilerini içerir.

Montajdaki parça adları `PRODUCT(` aramasıyla bulunabilir. Türkçe karakterler metinde
`G\\X2\\00F6\\X0\\vde` biçiminde kodlanmış olabilir. CAD programlarında aynı ad “Gövde” olarak
görüntülenir.

## Bağlantı ve karekodla paylaşım

AcademicAR projesine yüklenen `.step` veya `.stp` dosyası, tarayıcı için GLB, iPhone için USDZ
formatına otomatik olarak dönüştürülür. Her model için kalıcı bir bağlantı ve karekod
oluşturulur. Modelin telefonda açılması için uygulama kurulumu ve üyelik gerekmez.

Montaj parçaları dönüştürme sonrasında da ayrı katmanlar olarak korunur. **Katmanlar**
panelinde parça adları görüntülenir, kapak gibi dış parçalar gizlenerek iç mekanizma
gösterilebilir.

![AcademicAR görüntüleyicisinde rulman yatağı montajı, Katmanlar panelinde kapak ve vidalar gizli](/static/images/blog/tr/step-rulman-yatagi-katmanlar.webp)
*Sekiz parçalı rulman yatağı montajı. Kapak ve dört vida gizli, bronz burç ve mil görünür.
Parça adları ve renkler STEP dosyasından alınmıştır.*

STEP dosyasındaki ölçüler korunur ve model artırılmış gerçeklikte gerçek boyutuyla
görüntülenir. **Kesit düzlemi** aracı, montajın iç yapısını teknik resimdeki kesit görünüşüne
benzer biçimde gösterir.

## Sık karşılaşılan sorunlar

**Uzun süren dönüştürme:** Montajın tamamı yerine yalnızca gösterilecek alt montajın dışa
aktarılması önerilir. Vida dişleri, kabartma yazılar ve küçük bağlantı elemanları üçgen
sayısını artırır, sadeleştirilmeleri işlem süresini kısaltır.

**Eksik renkler:** Sorun genellikle dosyanın renk bilgisi olmadan dışa aktarılmasından
kaynaklanır. CAD programının STEP ayarlarında renk veya görünüm seçeneği açılmalı, AP214 veya
AP242 türü seçilmelidir.

**Gizli tasarımlar:** Kurum veya firma ortaklığıyla yürütülen projelerde yükleme öncesinde
paylaşım izni alınmalıdır. İç ayrıntıları çıkarılmış sade bir model çoğu gösterim için
yeterlidir.

## Sık sorulan sorular

### STEP dosyası nasıl açılır?

STEP dosyası bilgisayarda FreeCAD gibi bir CAD programıyla, kurulum yapılmadan ise Autodesk
Viewer ile tarayıcıda açılır.

### STP ile STEP arasında fark var mı?

Fark yoktur. İki uzantı da aynı formatı gösterir ve aynı programlarla açılır.

### STEP dosyası telefonda açılır mı?

Telefonlar STEP dosyasını doğrudan açamaz. Dosya GLB ve USDZ formatlarına dönüştürüldükten
sonra bağlantı üzerinden telefonda görüntülenebilir.

### STEP ile STL arasındaki fark nedir?

STEP kesin yüzeyleri ve parça bilgisini içerir, ölçülebilir ve düzenlenebilir. STL yalnızca
üçgenlerden oluşur ve 3 boyutlu baskıda kullanılır. Web üzerinde gösterim için GLB formatı
uygundur.

*STEP dosyaları için [ücretsiz deneme](/tr/auth/register)*
""",
    },
    {
        "slug": "powerpointe-3d-model-ekleme",
        "english": "add-3d-model-to-powerpoint",
        "title": "PowerPoint'e 3D model ekleme yöntemleri",
        "description": "PowerPoint'e 3D model nasıl eklenir? 3B Modeller menüsü, görsel, video ve karekod yöntemleri, desteklenen formatlar ve sorun çözümleri.",
        "date": "2026-12-31",
        "author": "AcademicAR",
        "tags": ["PowerPoint", "Sunum", "Ders"],
        "persona": "Akademisyenler ve öğrenciler için",
        "read_minutes": 5,
        "body": """![Perdede ve dizüstü bilgisayarda açık, 3D molekül modeli ve karekod bulunan bir slayt](/static/images/blog/covers/add-3d-model-to-powerpoint.webp)

Anatomik yapılar, moleküller ve makine parçaları, slaytta birkaç ayrı görsel yerine tek bir
3 boyutlu modelle gösterilebilir. PowerPoint sunumlarında bunun için dört yöntem bulunur. Uygun
yöntem; salon donanımına, PowerPoint sürümüne ve modelin yoğunluğuna göre belirlenir.

**Özet:** PowerPoint'te **Ekle → 3B Modeller → Bu Cihaz** yolundan GLB, FBX, OBJ, STL, PLY veya
3MF dosyası seçilir. Eklenen model, ortasındaki döndürme denetimiyle istenen açıya getirilir.
Özellik Microsoft 365'te, PowerPoint 2019'da ve sonraki sürümlerde bulunur.

![Slayta 3D model eklemenin dört yöntemi, üstünlükleri ve sınırları](/static/images/blog/tr/powerpoint-3d-secenekler.svg)

## 1. Modelin doğrudan slayta eklenmesi

1. **Ekle** sekmesinde **3B Modeller**, ardından **Bu Cihaz** seçilir.
2. Model dosyası belirlenir. Renkleri ve dokuları tek dosyada taşıyan GLB formatı önerilir.
3. Model, döndürme denetimiyle istenen açıya getirilir.
4. Hareketli geçiş için slayt çoğaltılır, ikinci slaytta modelin açısı değiştirilir ve
   **Geçişler** sekmesinden **Dönüşüm** seçilir. İki açı arasındaki hareket otomatik olarak
   oluşturulur.

Model sunum dosyasına kaydedilir ve gösterim sırasında internet bağlantısı gerekmez. Yoğun
taramalar dosya boyutunu artırır. Kesit alma ve parça gizleme araçları PowerPoint'te bulunmaz.

![3D model ve döndürme tutamaçları bulunan bir slayt](/static/images/blog/inline/add-3d-model-to-powerpoint-a.webp)

### Sık karşılaşılan sorunlar

**Menüde bulunmayan 3B Modeller düğmesi:** PowerPoint 2016 ve önceki sürümler bu özelliği
genellikle içermez. Bu sürümlerde görsel, video veya karekod yöntemi kullanılabilir.

**Açılmayan veya boş görünen GLB dosyası:** Web için hazırlanan GLB dosyaları çoğunlukla Draco
yöntemiyle sıkıştırılır. PowerPoint bu dosyaları okuyamayabilir, sıkıştırılmamış sürüm
kullanılmalıdır.

**Gri görünen OBJ modeli:** OBJ formatında renkler ayrı bir `.mtl` dosyasında ve doku
görsellerinde tutulur. Modelin tek bir GLB dosyasına dönüştürülmesi önerilir.

**Yavaşlayan sunum:** Modelin üçgen sayısı yüksektir. Slayt gösterimi için sadeleştirilmiş bir
kopya yeterlidir.

**Salon bilgisayarında açılmayan model:** Salondaki PowerPoint sürümü eski olabilir. Aynı
slaytta yedek bir görsel bulundurulması önerilir.

### PowerPoint'e hazır model dosyası

AcademicAR proje sayfasında her modelin altında bir **PowerPoint** bağlantısı bulunur. İndirilen
GLB dosyasında sıkıştırma kaldırılır, kayıtlı görünümde gizli olan katmanlar çıkarılır ve
400.000 üçgenin üzerindeki modeller sadeleştirilir. Dosya, **Ekle → 3B Modeller** yolundan
slayta eklenir.

![AcademicAR proje sayfasında modelin altındaki PowerPoint bağlantısı](/static/images/blog/tr/powerpoint-indirme.webp)

## 2. Görsel kullanımı

Görsel; bütün PowerPoint sürümlerinde, Google Slaytlar'da, Keynote'ta ve PDF ders notlarında
aynı biçimde görünür. Başlıca sınırı, modeli tek açıdan göstermesidir. İstenen açı
görüntüleyicide ayarlanır ve ekran görüntüsü alınır. Basılı materyal için ölçek çubuğu ve etiket
içeren yüksek çözünürlüklü çıktı, ücretli planlarda yer alır.

## 3. Kısa video kullanımı

Modelin dönüşü önceden kaydedilir ve **Ekle → Video** yolundan slayta eklenir. AcademicAR
görüntüleyicisindeki kayıt aracı, destekleyen tarayıcılarda MP4 dosyası oluşturur. Video
yöntemi, çevrimiçi yayınlanan ve kaydedilen dersler için uygundur.

## 4. Karekodla erişim

Karekod, modelin dinleyicilerin telefonunda açılmasını sağlar. Model her yönden incelenebilir ve
uyumlu telefonlarda artırılmış gerçeklikle bulunulan ortama yerleştirilebilir. Uygulama kurulumu
gerekmez.

![Perdedeki slaytta bulunan karekodu telefonuyla okutan dinleyiciler](/static/images/blog/inline/add-3d-model-to-powerpoint-b.webp)

Arka sıralardan okunabilmesi için karekodun slayt yüksekliğinin en az beşte biri büyüklüğünde
olması önerilir. AcademicAR'da model güncellendiğinde karekod değişmez. Önceki sunumlardaki kod
güncel modeli açar.

## Kullanım yerine göre yöntem seçimi

| Kullanım yeri | Önerilen yöntem |
|---|---|
| Kongre sunumu | Video ve karekod |
| Kendi bilgisayarıyla verilen ders | Slayta eklenmiş 3D model |
| Çevrimiçi veya kaydedilen ders | Video |
| Basılı ders notu | Görsel ve karekod |

PowerPoint, STEP formatını desteklemez. CAD modellerinin önce GLB formatına dönüştürülmesi
gerekir. Ayrıntılı bilgi: [STEP dosyası açma ve paylaşma](/tr/blog/step-dosyasi-nasil-acilir)

## Sık sorulan sorular

### PowerPoint'e 3D model nasıl eklenir?

Ekle sekmesinde 3B Modeller, ardından Bu Cihaz seçilir ve model dosyası slayta eklenir.

### PowerPoint hangi 3D formatları destekler?

GLB, FBX, OBJ, STL, PLY ve 3MF dosyaları desteklenir. Renkli modeller için GLB formatı önerilir.

### Dinleyiciler slayttaki modeli döndürebilir mi?

Slayttaki model yalnızca sunumu yapan kişi tarafından döndürülebilir. Slayta eklenen karekod,
dinleyicilerin modeli kendi telefonlarında incelemesini sağlar.

### PowerPoint'e eklenen 3D model Google Slaytlar'da çalışır mı?

PowerPoint'teki 3D modeller diğer programlara etkileşimli olarak aktarılmaz. Görsel, video ve
karekod bütün sunum programlarında kullanılabilir.

*Sunumlarda 3 boyutlu model için [ücretsiz deneme](/tr/auth/register)*
""",
    },
]

_BY_SLUG = {post["slug"]: post for post in POSTS_TR}
_BY_ENGLISH = {post["english"]: post["slug"] for post in POSTS_TR}


def turkish_posts() -> list[dict]:
    """Turkish posts, newest first."""
    return sorted(POSTS_TR, key=lambda post: post["date"], reverse=True)


def get_turkish_post(slug: str) -> dict | None:
    return _BY_SLUG.get(slug)


def turkish_slug(english: str) -> str | None:
    """The Turkish version's slug for an English post, if there is one."""
    return _BY_ENGLISH.get(english)


def english_slug(turkish: str) -> str | None:
    """The English post behind a Turkish slug; None for any other slug."""
    post = _BY_SLUG.get(turkish)
    return post["english"] if post else None
