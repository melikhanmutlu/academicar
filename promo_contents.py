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
            _video("tanitim-filmi-dna-yatay", "Yayından derse tek 3 boyutlu model",
                   "Bir DNA modelinin makalede, telefonda, sunumda ve derste kullanımı. Web sitesi ve toplantılar için yatay sürüm.", "1:03"),
            _video("tanitim-filmi-dna-dikey", "Yayından derse, dikey sürüm",
                   "Aynı içeriğin telefon ekranına uygun sürümü.", "1:03"),
            _video("genel-01-platform-tanitimi", "Akademik çalışmalar için 3 boyutlu model platformu",
                   "Yükleme, tarayıcıda inceleme ve karekodla paylaşım.", "0:28"),
        ],
    },
    {
        "id": "tibbi-film",
        "title": "Tıbbi tanıtım filmi",
        "layout": "film",
        "items": [
            _video("tanitim-filmi-yatay", "BT serisinden kongre sunumuna",
                   "Tıbbi görüntüden modele, sunuma ve karekodla paylaşıma kadar bütün adımlar. Web sitesi ve toplantılar için yatay sürüm.", "0:51"),
            _video("tanitim-filmi-dikey", "Tıbbi tanıtım filmi, dikey sürüm",
                   "Aynı içeriğin telefon ekranına uygun sürümü.", "0:51"),
            _video("reels-14-buyuk-yazi", "Anatomik yapılar için 3 boyutlu modeller",
                   "Üç anatomik model ve karekodla erişim.", "0:20"),
        ],
    },
    {
        "id": "genel",
        "title": "Genel tanıtım videoları",
        "layout": "four",
        "items": [
            _video("genel-02-dort-adimda-paylasim", "Dört adımda 3 boyutlu model paylaşımı",
                   "Dosyadan okurun telefonuna kadar bütün adımlar.", "0:27"),
            _video("genel-03-her-bilim-dali", "Her bilim dalı için 3 boyutlu model",
                   "Arkeoloji, botanik, makine, mimarlık, biyoloji ve tıptan örnekler.", "0:28"),
            _video("reels-28-dort-gorunum", "Dört ayrı şekil yerine tek model",
                   "Makaledeki dört görünümün tek 3 boyutlu modelde toplanması.", "0:19"),
            _video("genel-05-tek-baglanti", "3 boyutlu model için tek bağlantı",
                   "Bilgisayar ve telefonda uygulama gerektirmeyen erişim.", "0:23"),
            _video("genel-06-inceleme-araclari", "3 boyutlu modelde katman, kesit ve etiket",
                   "Modelin yapısını açıklayan inceleme araçları.", "0:32"),
            _video("genel-07-bes-kullanim-alani", "Tek modelin akademik kullanım alanları",
                   "Aynı modelin farklı akademik çalışmalarda kullanımı.", "0:25"),
            _video("genel-08-dosyadan-ar", "3D dosyadan artırılmış gerçekliğe",
                   "Mimari modelin yüklenmesi ve masa üzerinde temsili görünümü.", "0:26"),
            _video("reels-19-piksel", "Üç adımda 3 boyutlu model paylaşımı",
                   "Yükleme, karekod ve telefonda görüntüleme adımları.", "0:22"),
        ],
    },
    {
        "id": "urun",
        "title": "Platform kullanımı",
        "layout": "wide",
        "items": [
            _video("bt-yukleme", "BT serisi yükleme",
                   "Serinin ZIP olarak yüklenmesi, kemik ayarının seçimi ve modelin tarayıcıda açılması. Bekleme süreleri kısaltılmıştır.", "0:59"),
            _video("internetsiz-sunum", "İnternet bağlantısı olmadan sunum",
                   "Bilgisayara kaydedilen slaytların ve 3 boyutlu modelin bağlantı kesildikten sonra kullanımı.", "0:53"),
            _video("kurum-paneli", "Kurum paneli",
                   "Üyelerin, modellerin ve kalan kotanın tek panelden takibi.", "0:45"),
        ],
    },
    {
        "id": "kongre",
        "title": "Kısa videolar: kongre ve vaka sunumu",
        "layout": "tall",
        "items": [
            _video("reels-25-slaytta-model", "Slayt içinde dönen 3 boyutlu model",
                   "Pelvis modelinin sunum sırasında gösterimi ve karekodla paylaşımı.", "0:21"),
            _video("reels-02-internet-cekmezse", "İnternet olmadan 3 boyutlu sunum",
                   "Slaytların ve modellerin kongre öncesinde bilgisayara kaydedilmesi.", "0:21"),
            _video("reels-03-posterde-karekod", "Kongre posterinde karekodla 3D model",
                   "Posterdeki karekodla modele telefondan erişim.", "0:20"),
            _video("reels-24-poster-guncelleme", "Asılı posterde güncellenen model",
                   "Model yenilendiğinde posterdeki karekodun aynı kalması.", "0:21"),
            _video("reels-21-fasiyal-sinir", "Fasiyal sinirin 3 boyutlu gösterimi",
                   "Kemik katmanının gizlenmesiyle sinirin ve komşu yapıların gösterimi.", "0:18"),
        ],
    },
    {
        "id": "bt",
        "title": "Kısa videolar: BT ve segmentasyondan modele",
        "layout": "tall",
        "items": [
            _video("reels-04-bt-serisinden-modele", "Anonim BT serisinden 3 boyutlu model",
                   "136 kesitlik anonim bir seriden kemik modeli.", "0:24"),
            _video("reels-12-rontgenden-modele", "BT taramasından 3 boyutlu kemik modeli",
                   "Kemiğin diğer dokulardan ayrılması ve modelin her yönden incelenmesi.", "0:20"),
            _video("reels-06-segmentasyonu-paylasma", "Segmentasyonun 3D model olarak paylaşımı",
                   "3D Slicer segmentasyonunun katmanlı modele dönüştürülmesi.", "0:20"),
            _video("reels-13-baglantiyla-paylasim", "3 boyutlu modelin bağlantıyla paylaşımı",
                   "Program kurulmadan ve üye olunmadan tarayıcıdan erişim.", "0:22"),
            _video("reels-10-modelin-ici", "3 boyutlu modelde düzlemsel kesit",
                   "Kesit düzlemiyle iç yapıların gösterimi.", "0:21"),
        ],
    },
    {
        "id": "ders",
        "title": "Kısa videolar: ders ve laboratuvar",
        "layout": "four",
        "items": [
            _video("reels-30-butun-sinif", "Tek karekodla bütün sınıfta model",
                   "Aynı modelin her öğrencinin kendi telefonunda incelenmesi.", "0:19"),
            _video("reels-26-krater", "Derste Ay kraterinin 3 boyutlu modeli",
                   "Linné kraterinde döndürme, kesit ve ölçüm.", "0:26"),
            _video("reels-31-ders-notu-sahneler", "Ders notunda karekodlu sahneler",
                   "Kayıtlı her sahne için ayrı karekod.", "0:21"),
            _video("reels-29-tek-aci", "Tek açıdan görünen asteroit",
                   "Toutatis asteroidinin şeklinin model çevrilince anlaşılması.", "0:22"),
            _video("reels-27-mars-helikopteri", "Masa üzerinde Mars helikopteri",
                   "Karekodla açılan modelin artırılmış gerçeklikte temsili gösterimi.", "0:22"),
            _video("reels-07-dersten-sonra", "Ders sonrasında modele öğrenci erişimi",
                   "Ders notundaki karekodla etiketli modele erişim.", "0:21"),
            _video("reels-16-beyaz-tahta", "Tahta çiziminden 3 boyutlu modele",
                   "Kemik çiziminin ardından modelin her yönden gösterimi.", "0:20"),
            _video("reels-20-sergi", "Kurumun 3 boyutlu modelleri için ortak sayfa",
                   "Her model için ayrı karekod ve telefonda görünüm.", "0:20"),
        ],
    },
    {
        "id": "tez",
        "title": "Kısa videolar: tez, makale ve kurum",
        "layout": "four",
        "items": [
            _video("reels-23-juride-model", "Jüri sorusuna 3 boyutlu modelle yanıt",
                   "Tezdeki karekodla damar modelinin telefonda gösterimi.", "0:22"),
            _video("reels-22-yayinda-model", "Makaledeki şekilden 3 boyutlu modele",
                   "Basılı bir DNA şeklinin karekodla her yönden gösterimi.", "0:19"),
            _video("reels-17-modelde-olcum", "3 boyutlu model üzerinde mesafe ölçümü",
                   "İki nokta arasındaki mesafenin model üzerinde gösterimi.", "0:20"),
            _video("reels-09-kurumun-modelleri", "Kurumun 3D modelleri için ortak panel",
                   "Üyelik sona erdiğinde de kurumda kalan modeller.", "0:20"),
        ],
    },
    {
        "id": "sunum",
        "title": "Kurum sunumu ve yatay katalog",
        "layout": "deck",
        "items": [
            _pdf("kurum-sunumu", "AcademicAR kurum sunumu",
                 "Tıp fakülteleri ve eğitim hastaneleri için genel tanıtım: modelin hazırlanması, tez ve kongrede kullanımı, "
                 "kurumsal yönetim, hasta verisinin korunması ve lisans. 10 slayt, 16:9.", 10),
            _pdf("genel-katalog-yatay", "Genel katalog, yatay",
                 "Bütün bilim dalları için platform tanıtımı: karekodla erişim, canlı sunum, kurumsal arşiv ve lisans "
                 "seçenekleri. Ekranda okuma ve sunum için. 8 sayfa, A4 yatay.", 8, "genel-katalog-yatay-baski"),
        ],
    },
    {
        "id": "brosur",
        "title": "Kataloglar ve LinkedIn belgeleri",
        "layout": "tall",
        "items": [
            _pdf("genel-katalog", "Genel katalog",
                 "Bütün bilim dalları için platform tanıtımı: karekodla erişim, canlı sunum ve lisans seçenekleri. 8 sayfa, A4.",
                 8, "genel-katalog-baski"),
            _pdf("medikal-katalog", "Medikal katalog",
                 "Model hazırlama, akademik kullanım alanları ve lisans seçenekleri. 8 sayfa, A4.", 8, "medikal-katalog-baski"),
            _pdf("veri-guvenligi", "Hasta verisinin işlenmesi ve korunması",
                 "Etik kurullar ve bilgi işlem birimleri için tek sayfalık bilgilendirme.", 1),
            _pdf("linkedin-bt-serisi", "LinkedIn: BT serisinden sunuma 3D model",
                 "Yüklemeden sunuma kadar bütün adımlar, 7 sayfalık kaydırmalı gönderi.", 7),
            _pdf("linkedin-bolum-modelleri", "LinkedIn: kurumsal model arşivi",
                 "Bölüm modellerinin ortak arşivi, 6 sayfalık kaydırmalı gönderi.", 6),
        ],
    },
    {
        "id": "stant",
        "title": "El ilanları ve stant",
        "layout": "tall",
        "items": [
            _pdf("flyer-cerrahlar-a5", "El ilanı: cerrahlar",
                 "Kongre sunumunda 3 boyutlu vaka modeli, iki yüzlü A5.", 2),
            _pdf("flyer-asistanlar-a5", "El ilanı: tez hazırlayanlar",
                 "Uzmanlık tezinde 3 boyutlu model kullanımı, iki yüzlü A5.", 2),
            _pdf("flyer-anatomi-a5", "El ilanı: anatomi dersi",
                 "Anatomi dersinde 3 boyutlu model paylaşımı, iki yüzlü A5.", 2),
            _pdf("rollup-85x200cm", "Roll-up",
                 "Kongre standı için 85 × 200 cm baskı dosyası.", 1),
            _pdf("masa-karti-a6", "Masa kartı",
                 "Örnek modele karekodla erişim, iki yüzlü A6.", 2),
        ],
    },
]
