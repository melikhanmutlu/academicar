"""Videos and print files shown on /icerikler (unlisted page, shared by link).

Files live in static/icerikler/: <slug>.mp4 + <slug>.webp (cover), or
<slug>.pdf + <slug>-<page>.webp (page previews).
"""


def _video(slug, title, text, length):
    return {"kind": "video", "slug": slug, "title": title, "text": text, "length": length}


def _pdf(slug, title, text, pages, print_slug=None):
    return {"kind": "pdf", "slug": slug, "title": title, "text": text, "pages": pages, "print_slug": print_slug}


SECTIONS = [
    {
        "id": "film",
        "title": "Tanıtım filmi",
        "layout": "film",
        "items": [
            _video("tanitim-filmi-yatay", "BT serisinden kongre salonuna",
                   "Bir BT serisi 3 boyutlu modele dönüşüyor, sunuma ekleniyor ve dinleyicilerin telefonunda açılıyor. Web sitesi, YouTube ve toplantılar için yatay sürüm.", "1:08"),
            _video("tanitim-filmi-dikey", "Tanıtım filmi, dikey",
                   "Aynı filmin telefonda izlenecek sürümü.", "1:08"),
            _video("reels-14-buyuk-yazi", "17 saniyede AcademicAR",
                   "Siteyi hiç duymamış birine gönderebileceğiniz en kısa anlatım.", "0:17"),
        ],
    },
    {
        "id": "urun",
        "title": "Ürün ekranda nasıl çalışıyor?",
        "layout": "wide",
        "items": [
            _video("bt-yukleme", "BT serisi yükleme",
                   "Seriyi ZIP olarak yüklüyor, kemiği seçiyor ve modeli tarayıcıda açıyoruz. Bekleme süreleri kısaltıldı.", "0:59"),
            _video("internetsiz-sunum", "İnternet olmadan sunum",
                   "Sunumu bilgisayara kaydedip bağlantıyı kesiyoruz. Slaytlar ve 3 boyutlu model açılmaya devam ediyor.", "0:54"),
            _video("kurum-paneli", "Kurum paneli",
                   "Bir bölümün üyelerini, modellerini ve kalan kotasını nereden takip ettiğini gösteriyor.", "0:49"),
        ],
    },
    {
        "id": "kongre",
        "title": "Kısa videolar: kongre ve vaka sunumu",
        "layout": "tall",
        "items": [
            _video("reels-21-fasiyal-sinir", "Fasiyal siniri göstermek",
                   "Temporal kemiği gizleyip içindeki siniri ve komşu yapıları gösteriyoruz.", "0:21"),
            _video("reels-01-arkadan-goruntu", "“Arkadan görüntüsü var mı?”",
                   "Salondan gelen bu soruda modeli çevirip istenen açıyı gösterebilirsiniz.", "0:26"),
            _video("reels-02-internet-cekmezse", "Salonda internet çekmezse",
                   "Önceden kaydedilen sunumda model bağlantı olmadan da açılıyor.", "0:20"),
            _video("reels-03-posterde-karekod", "Kongre posterinde karekod",
                   "Postere bakan kişi karekodu okutup modeli telefonunda çeviriyor.", "0:18"),
            _video("reels-08-karekod-basildiktan-sonra", "Karekod basıldıktan sonra",
                   "Modeli değiştirseniz de baskıdaki karekod aynı kalıyor ve yeni modeli açıyor.", "0:22"),
        ],
    },
    {
        "id": "bt",
        "title": "Kısa videolar: BT ve segmentasyondan modele",
        "layout": "tall",
        "items": [
            _video("reels-04-bt-serisinden-modele", "BT serisinden 3 boyutlu model",
                   "136 kesitlik bir seriden kemik modelinin nasıl çıktığını gösteriyor.", "0:23"),
            _video("reels-12-rontgen", "Siyah beyaz görüntüden modele",
                   "Aynı konuyu röntgen filmi görünümünde anlatan daha kısa bir video.", "0:19"),
            _video("reels-06-segmentasyonu-paylasma", "Segmentasyonu paylaşmak",
                   "3D Slicer’da hazırlanan segmentasyon, katmanlı bir modele ve bağlantıya dönüşüyor.", "0:23"),
            _video("reels-13-mesajlasma", "Hocaya mesajla model göndermek",
                   "Ekran görüntüsü yerine bağlantı gönderiyorsunuz, model telefonda açılıyor.", "0:21"),
            _video("reels-10-modelin-ici", "Modelin içini göstermek",
                   "Kesit düzlemini ilerletip arkada kalan yapıları açıyoruz.", "0:20"),
        ],
    },
    {
        "id": "ders",
        "title": "Kısa videolar: ders ve anatomi",
        "layout": "tall",
        "items": [
            _video("reels-07-dersten-sonra", "Dersten sonra evde",
                   "Öğrenci, derste gördüğü kemiği evde telefonundan yeniden açıyor.", "0:22"),
            _video("reels-11-amfi", "Amfide herkesin telefonunda",
                   "Slayttaki karekodu okutan öğrenciler modeli kendileri çeviriyor.", "0:22"),
            _video("reels-16-karatahta", "Karatahtadan 3 boyuta",
                   "Tahtaya çizilen kemik derste 3 boyutlu modele dönüşüyor.", "0:20"),
            _video("reels-15-masada-ar", "Kalp modeli masanın üstünde",
                   "Artırılmış gerçeklik destekleyen telefonlarda model masada duruyor gibi görünüyor.", "0:20"),
            _video("reels-20-muze", "Bölümün anatomi müzesi",
                   "Modeller tek sayfada toplanıyor, her birinin kendi karekodu oluyor.", "0:21"),
        ],
    },
    {
        "id": "tez",
        "title": "Kısa videolar: tez, makale ve bölüm",
        "layout": "tall",
        "items": [
            _video("reels-05-tez-savunmasi", "Tez savunmasında model",
                   "Tezde tek açıdan basılan modeli jürinin önünde çevirebilirsiniz.", "0:22"),
            _video("reels-18-kagit-kolaj", "Makaledeki şeklin yanına karekod",
                   "Okuyan kişi şekildeki modeli telefonunda çevirip bakabiliyor.", "0:19"),
            _video("reels-17-teknik-cizim", "Model üzerinde ölçüm",
                   "İki noktaya dokununca aradaki mesafe çıkıyor. Eğitim içindir, klinik karar için kullanılmaz.", "0:19"),
            _video("reels-09-bolumun-modelleri", "Bölümün modelleri tek sayfada",
                   "Asistan ayrıldığında modeller onunla gitmiyor, bölümün sayfasında kalıyor.", "0:22"),
            _video("reels-19-piksel-oyun", "Üç adımda model paylaşmak",
                   "Yükleme, karekod ve telefonda açma adımlarını eski bir bilgisayar oyunu gibi anlatıyor.", "0:20"),
        ],
    },
    {
        "id": "brosur",
        "title": "Katalog ve el ilanları",
        "layout": "tall",
        "items": [
            _pdf("medikal-katalog", "Medikal katalog",
                 "Modelin hazırlanmasını, sunumda kullanımını ve fiyatları anlatıyor. 8 sayfa, A4.", 8, "medikal-katalog-baski"),
            _pdf("veri-guvenligi", "Yüklenen tarama nereye gidiyor?",
                 "Hasta verisi ve dosyaların saklanması hakkında tek sayfalık bilgi notu.", 1),
            _pdf("flyer-cerrahlar-a5", "El ilanı: cerrahlar",
                 "Kongrede vaka sunan hekimler için, iki yüzlü A5.", 2),
            _pdf("flyer-asistanlar-a5", "El ilanı: tez hazırlayanlar",
                 "Uzmanlık tezine model eklemek isteyen asistanlar için, iki yüzlü A5.", 2),
            _pdf("flyer-anatomi-a5", "El ilanı: anatomi dersi",
                 "Modelleri öğrencileriyle paylaşmak isteyen hocalar için, iki yüzlü A5.", 2),
        ],
    },
    {
        "id": "stant",
        "title": "Stant ve LinkedIn",
        "layout": "four",
        "items": [
            _pdf("rollup-85x200cm", "Roll-up",
                 "Kongre standı için 85 × 200 cm baskı dosyası.", 1),
            _pdf("masa-karti-a6", "Masa kartı",
                 "Standa gelenlerin örnek modeli telefonunda açması için, iki yüzlü A6.", 2),
            _pdf("linkedin-bt-serisi", "LinkedIn: BT serisi sunuma nasıl eklenir?",
                 "Yüklemeden sunuma kadar olan adımlar, 7 sayfalık kaydırmalı gönderi.", 7),
            _pdf("linkedin-bolum-modelleri", "LinkedIn: asistan ayrılınca modeller",
                 "Bölümün modellerini tek hesapta tutmayı anlatan 6 sayfalık kaydırmalı gönderi.", 6),
        ],
    },
]
