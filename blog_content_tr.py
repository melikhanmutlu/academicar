"""Turkish blog posts, served at /tr/blog/<slug>.

Written for Turkish readers from the English posts in ``blog_content.py``
(``english`` names that post), one or two at a time: a large batch of
translations at once is what search engines treat as scaled content. Adding a
post = append a dict to ``POSTS_TR``. A Turkish slug must not equal any English one.
"""
from __future__ import annotations

POSTS_TR: list[dict] = [
    {
        "slug": "step-dosyasi-nasil-acilir",
        "english": "open-step-stp-file-online",
        "title": "STEP (STP) Dosyası Nedir, Nasıl Açılır?",
        "description": "STEP ve STP dosyası nedir, hangi programla açılır? Ücretsiz seçenekler, AutoCAD'de açma, telefonda görüntüleme ve sık yaşanan sorunların çözümü.",
        "date": "2026-12-31",
        "author": "AcademicAR",
        "tags": ["STEP", "CAD", "3D görüntüleyici"],
        "persona": "Mühendisler ve öğrenciler için",
        "read_minutes": 6,
        "body": """![Yarısı kesin yüzeylerle, yarısı üçgen ağla gösterilen bir vana montajının kesiti](/static/images/blog/covers/open-step-stp-file-online.webp)

Bir tedarikçi, hocanız ya da proje arkadaşınız size uzantısı `.step` veya `.stp` olan
bir dosya gönderdi ve çift tıklayınca hiçbir şey olmadı. Bu normal, çünkü Windows ve
macOS bu dosyayı kendi başına açamaz. Aşağıda dosyanın ne olduğunu ve elinizdeki işe
göre hangi yolun uygun olduğunu bulacaksınız.

**Kısa cevap:** STEP, farklı CAD programlarının birbirinin çizimini okuyabilmesi için
kullanılan ortak 3D dosya formatıdır. `.step` ile `.stp` aynı şeydir. Bilgisayarda
ücretsiz açmak için **FreeCAD** kurabilir, kurulum istemiyorsanız tarayıcıda **Autodesk
Viewer** kullanabilirsiniz. Modeli telefonda birine göstermek için ise GLB formatına
çevirip bağlantısını göndermek gerekir.

## STEP dosyası nedir?

STEP, *Standard for the Exchange of Product model data* adının kısaltmasıdır ve ISO 10303
standardıyla tanımlanır. SolidWorks'te çizilmiş
bir parçayı CATIA, Inventor veya Fusion kullanan birine göndermenin en güvenli yolu
genellikle budur.

STL gibi formatlar modeli küçük üçgenlerle anlatır. STEP ise yüzeyleri, kenarları ve
katıları matematiksel olarak tanımlar. Bir delik gerçekten silindirdir, çapı ölçülebilir
ve sonradan düzenlenebilir. Birden fazla parçadan oluşan montajlarda parça adları,
konumları ve çoğu zaman renkleri de dosyanın içindedir.

Tarayıcılar ve telefonlar bu matematiksel yüzeyleri doğrudan çizemez. Önce modelin
üçgenlere bölünmesi gerekir. STEP dosyasının telefonda açılmamasının nedeni budur.

![STEP dosyasındaki kesin yüzeylerin üçgen ağa çevrilmesi](/static/images/blog/tr/step-yuzey-ve-ucgen.svg)

## STEP dosyası hangi programla açılır?

| Ne yapmak istiyorsunuz? | Ne kullanabilirsiniz? | Nerede çalışır? |
|---|---|---|
| Modeli ölçmek veya düzenlemek | **FreeCAD** (ücretsiz) ya da SolidWorks, Inventor, Fusion gibi bir CAD programı | Bilgisayar |
| Kurulum yapmadan bir kez bakmak | **Autodesk Viewer** (ücretsiz hesap gerekir) | Bilgisayardaki tarayıcı |
| AutoCAD'e almak | `IMPORT` komutu | Windows ve Mac |
| Başkalarına telefonda ve AR'de göstermek | AcademicAR gibi bir çevrimiçi görüntüleyici | Her tarayıcı, iPhone ve Android |

Dosyayı yalnızca kendiniz inceleyecekseniz ilk iki satır yeterli. Jüriye, müşteriye ya da
CAD programı olmayan bir ekip arkadaşına gösterecekseniz son satır işinizi kolaylaştırır.

### AutoCAD'de STEP dosyası açmak

STEP dosyası AutoCAD'in normal "Aç" penceresinden gelmez. Komut satırına `IMPORT` yazın,
dosya türü olarak STEP'i seçip dosyayı gösterin. Parçalar çizime 3D katı olarak eklenir.

## Dosyanın içine Not Defteri ile bakabilirsiniz

STEP aslında düz metindir. Dosya bir programda açılmıyorsa ya da kimin gönderdiğinden
emin değilseniz Not Defteri ile açıp ilk satırlarına bakmak çok şey anlatır. Bu yazı için
hazırladığımız örnek rulman yatağının başı şöyle:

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

- İlk satırda `ISO-10303-21` yazmıyorsa dosya bozuktur ya da uzantısı yanlış verilmiştir.
- `FILE_NAME` satırı dosyayı hangi programın yazdığını gösterir. Renk veya ölçü sorunlarında
  nereye bakacağınızı buradan anlarsınız.
- `FILE_SCHEMA` satırı STEP'in türünü söyler: `CONFIG_CONTROL_DESIGN` AP203,
  `AUTOMOTIVE_DESIGN` AP214, `AP242...` ise AP242 demektir. AP203'te renkler
  gelmeyebilir. AP214 renkleri taşır. AP242 bunlara tolerans gibi üretim bilgilerini ekler.

Metinde `PRODUCT(` araması yaparsanız montajdaki parçaların adlarını da görürsünüz. Türkçe
harfler burada `G\\X2\\00F6\\X0\\vde` gibi kodlanmış durabilir. Bu bir hata değildir, CAD programı
bunu "Gövde" olarak gösterir.

## STEP dosyasını bağlantıyla paylaşmak

Karşınızdaki kişinin CAD programı yoksa ona STEP göndermek pek işe yaramaz. AcademicAR'da
bir proje açıp `.step` veya `.stp` dosyanızı yüklediğinizde model arka planda GLB'ye, iPhone
için de USDZ'ye çevrilir. Size bir bağlantı ve bir karekod verilir. Karşı taraf bunu
telefonunda açar, program kurmaz ve üye olmaz.

Montajdaki parçalar ayrı ayrı kalır. **Katmanlar** panelinde parça adlarını görür, kapağı
gizleyip içindeki mekanizmayı gösterebilirsiniz.

![AcademicAR görüntüleyicisinde rulman yatağı montajı, Katmanlar panelinde kapak ve vidalar gizli](/static/images/blog/tr/step-rulman-yatagi-katmanlar.webp)
*Yazıda kullandığımız sekiz parçalı rulman yatağı. Parça adları ve renkler STEP dosyasından
geldi. Kapak ve dört vida gizlenince bronz burç ile mil görünüyor.*

STEP dosyasındaki ölçüler korunduğu için model artırılmış gerçeklikte gerçek boyutuyla
görünür. Bitirme projesi sunumunda parçayı masanın üzerinde göstermek için bu yeterlidir.
**Kesit düzlemi** aracıyla da montajı teknik resimdeki kesit görünüşü gibi kesebilirsiniz.

## Sık yaşanan sorunlar

**Dosya çok büyük ve dönüştürme bitmiyor.** Bütün makine yerine göstermek istediğiniz alt
montajı dışa aktarın. Vida dişleri, kabartma yazılar ve küçük bağlantı elemanları üçgen sayısını
çok artırır, mümkünse bunları sadeleştirin.

**Renkler gelmedi.** Büyük olasılıkla dosya renksiz dışa aktarılmıştır. CAD programınızın STEP
dışa aktarma ayarlarında renk veya görünüm seçeneğini açın ve AP214 ya da AP242 seçin.

**Tasarım gizli.** Bir firmayla yürüttüğünüz projede modeli yüklemeden önce paylaşma izniniz
olduğundan emin olun. Çoğu zaman iç ayrıntıları çıkarılmış sade bir model de yeterlidir.

## Sık sorulan sorular

### STP ile STEP arasında fark var mı?

Hayır. İki uzantı da aynı formattır ve aynı programlarla açılır.

### STEP dosyası telefonda açılır mı?

Doğrudan açılmaz. Önce GLB ve USDZ formatlarına çevrilmesi gerekir. Dosyayı çevrimiçi bir
görüntüleyiciye yükleyip bağlantısını telefonda açabilirsiniz.

### STEP dosyasını ücretsiz açan program hangisi?

FreeCAD, Windows, macOS ve Linux'ta STEP dosyalarını ücretsiz açar ve düzenler. Yalnızca
bakacaksanız tarayıcıda çalışan Autodesk Viewer da yeterlidir.

### STEP ile STL arasındaki fark nedir?

STEP kesin yüzeyleri ve parça bilgisini saklar, bu yüzden ölçülebilir ve düzenlenebilir. STL
yalnızca üçgenlerden oluşur ve 3D yazıcılar için kullanılır. Baskı alacaksanız STEP dosyasını
STL'ye, internette gösterecekseniz GLB'ye çevirin.

*Elinizde bir STEP dosyası varsa [ücretsiz hesap açıp](/tr/auth/register) yükleyebilir,
bağlantısını hemen telefonunuzda deneyebilirsiniz.*
""",
    },
    {
        "slug": "powerpointe-3d-model-ekleme",
        "english": "add-3d-model-to-powerpoint",
        "title": "PowerPoint'e 3D Model Nasıl Eklenir?",
        "description": "PowerPoint sunumuna 3D model eklemenin dört yolu: 3B Modeller menüsü, görsel, video ve karekod. 3B Modeller düğmesi yoksa ne yapacağınız da burada.",
        "date": "2026-12-31",
        "author": "AcademicAR",
        "tags": ["PowerPoint", "Sunum", "Ders"],
        "persona": "Akademisyenler ve öğrenciler için",
        "read_minutes": 6,
        "body": """![Perdede ve dizüstü bilgisayarda açık, 3D molekül modeli ve karekod bulunan bir slayt](/static/images/blog/covers/add-3d-model-to-powerpoint.webp)

Bir kırığın, bir molekülün ya da bir makine parçasının üç ayrı açıdan çekilmiş resmini
anlatmak yerine modeli slaytta döndürmek hem daha kısa sürer hem daha iyi anlaşılır.
PowerPoint'te bunun birkaç yolu var ve hangisinin uygun olduğu salona, bilgisayara ve
modele göre değişiyor.

**Kısa cevap:** PowerPoint'te **Ekle → 3B Modeller → Bu Cihaz** yolunu izleyip GLB, FBX, OBJ,
STL, PLY veya 3MF dosyanızı seçin. Modelin ortasındaki 3B denetimini sürükleyerek
döndürün. Bu özellik Microsoft 365'te ve PowerPoint 2019 ile sonrasında bulunur.

![Slayta 3D model eklemenin dört yolu ve her birinin artıları, eksileri](/static/images/blog/tr/powerpoint-3d-secenekler.svg)

## 1. Modeli doğrudan slayta ekleyin

1. **Ekle** sekmesinde **3B Modeller**’e, ardından **Bu Cihaz**’a tıklayın.
2. Model dosyanızı seçin. Elinizde birkaç format varsa GLB'yi tercih edin, çünkü renkleri ve
   dokuları tek dosyada taşır.
3. Modeli 3B denetimiyle istediğiniz açıya getirin.
4. Hareket istiyorsanız slaydı çoğaltın, ikinci slaytta modeli başka bir açıya çevirin ve
   **Geçişler** sekmesinden **Dönüşüm** geçişini seçin. PowerPoint iki açı arasında modeli
   kendisi döndürür.

Model dosyanın içine kaydedilir, yani sunumu yaparken internet gerekmez. Buna karşılık yoğun
taramalar sunumu ağırlaştırır, kesit alma ve parça gizleme gibi araçlar da yoktur.

![3D model ve döndürme tutamaçları bulunan bir slayt](/static/images/blog/inline/add-3d-model-to-powerpoint-a.webp)

### 3B Modeller düğmesi yoksa veya model açılmıyorsa

**Düğme görünmüyor.** Sürümünüz büyük olasılıkla PowerPoint 2016 veya daha eskidir. Bu durumda
aşağıdaki görsel, video veya karekod yollarını kullanın.

**GLB dosyası açılmıyor ya da boş geliyor.** İnternet için hazırlanan GLB dosyaları çoğu zaman
Draco adlı bir yöntemle sıkıştırılır ve PowerPoint bunları okuyamayabilir. Dosyanın
sıkıştırılmamış halini kullanın.

**OBJ modeli gri görünüyor.** OBJ dosyasının renkleri ayrı bir `.mtl` dosyasında ve doku
resimlerinde durur. Modeli önce tek bir GLB dosyasına çevirin.

**Sunum yavaşladı.** Modelin üçgen sayısı fazladır. Slaytta dönen bir model için tarama
ayrıntısına gerek yoktur, sadeleştirilmiş bir kopya kullanın.

**Kendi bilgisayarımda açılıyor, salondakinde açılmıyor.** Salondaki PowerPoint eski olabilir.
Aynı slayta bir de görsel koyun ya da kendi bilgisayarınızla sunun.

### AcademicAR'dan PowerPoint'e hazır dosya

Modeliniz AcademicAR'daysa proje sayfasında modelin altındaki **PowerPoint** bağlantısına
tıklayın. İnen GLB dosyasında sıkıştırma kaldırılmıştır, kaydettiğiniz görünümde gizli olan
katmanlar çıkarılmıştır, 400.000 üçgenden yoğun modeller de sadeleştirilmiştir. Dosyayı
**Ekle → 3B Modeller** yolundan eklemeniz yeterli.

![AcademicAR proje sayfasında modelin altındaki PowerPoint bağlantısı](/static/images/blog/tr/powerpoint-indirme.webp)

## 2. Görsel kullanın

En az sorun çıkaran yol budur. Her PowerPoint sürümünde, Google Slaytlar'da, Keynote'ta ve
PDF'e çevrilen ders notunda aynı görünür. Tek dezavantajı tek açı göstermesidir. Modeli
görüntüleyicide istediğiniz açıya getirip ekran görüntüsü alabilir, basılı materyalde ölçek
çubuğu ve etiketler gerekiyorsa ücretli planlardaki şekil çıktısını kullanabilirsiniz.

## 3. Kısa bir video ekleyin

Canlı gösterimde risk almak istemiyorsanız modelin dönüşünü önceden kaydedin. AcademicAR
görüntüleyicisindeki kayıt aracı, destekleyen tarayıcılarda MP4 dosyası üretir. Bunu
**Ekle → Video** ile slayta koyabilirsiniz. Çevrimiçi yayınlanan veya kaydedilen derslerde de
en rahat sonuç bu yöntemle alınır.

## 4. Slayta karekod koyun

İlk üç yolda modeli yalnızca siz çevirirsiniz. Karekodu okutan dinleyici ise modeli kendi
telefonunda açar, döndürür, isterse artırılmış gerçeklikle sırasının üzerine yerleştirir.
Uygulama kurması gerekmez.

![Perdedeki slaytta bulunan karekodu telefonuyla okutan dinleyiciler](/static/images/blog/inline/add-3d-model-to-powerpoint-b.webp)

Arka sıralardan da okunması için karekodu slayt yüksekliğinin en az beşte biri kadar
büyük yapın. AcademicAR'da modeli sonradan güncelleseniz bile karekod değişmez, geçen
yılın sunumundaki kod yeni modeli açar.

## Hangisini seçmelisiniz?

Kongrede kısa bir konuşma yapacaksanız slayta video, köşeye de karekod koyun. Video
hemen her bilgisayarda oynar, merak eden de modeli kendisi açar. Kendi
bilgisayarınızla ders anlatıyorsanız modeli doğrudan eklemek daha esnektir, çünkü gelen
soruya göre modeli o anda çevirebilirsiniz. Basılı ders notu için görsel yeterlidir.

Modeliniz CAD programından geliyorsa önce
[STEP dosyasının nasıl açıldığına](/tr/blog/step-dosyasi-nasil-acilir) bakın. PowerPoint
STEP formatını kabul etmez, dosyayı GLB'ye çevirmeniz gerekir.

## Sık sorulan sorular

### PowerPoint hangi 3D formatları açar?

GLB, FBX, OBJ, STL, PLY ve 3MF dosyalarını ekleyebilirsiniz. Renkli modellerde en sorunsuz
sonucu genellikle GLB verir.

### Dinleyiciler slayttaki modeli kendileri döndürebilir mi?

Slayta eklenen modeli yalnızca sunumu yapan kişi döndürebilir. Dinleyicilerin de incelemesi
için slayta modeli telefonda açan bir karekod koyun.

### PowerPoint'e eklediğim 3D model Google Slaytlar'da çalışır mı?

Hayır, PowerPoint'in 3D modelleri başka programlara etkileşimli olarak geçmez. Görsel, video
ve karekod ise her yerde çalışır.

### 3B Modeller neden menüde görünmüyor?

Büyük olasılıkla PowerPoint 2016 veya daha eski bir sürüm kullanıyorsunuz. Özellik Microsoft
365'te ve PowerPoint 2019 ile sonraki sürümlerde bulunur.

*Modelinizi bir sonraki sunumda denemek için [ücretsiz hesap açın](/tr/auth/register),
dosyanızı yükleyin ve karekodunu slayta ekleyin.*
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
