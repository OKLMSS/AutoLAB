# Agentic-Lab: Otonom Laboratuvar Şablonu — Final Değerlendirme Raporu


Melih Suer Şentürk · 1242606006 · 25 Aralık 2026


## 1. Özet

Bu rapor, Agentic-Lab şablonunun bileşenlerinin katkısını ölçen değerlendirmenin sonuçlarını verir. Sistem tektir; bileşenleri sırayla açılarak dört koşul oluşturulmuş ve her koşul aynı 12 görevle çalıştırılmıştır. Ölçüm iki ayrı dil modeliyle tekrarlanmıştır: bulutta çalışan güçlü bir model (Groq, openai/gpt-oss-120b) ile 240 koşuluk tasarım (4 × 12 × 5) hedeflenmiş, ücretsiz katmanın günlük token sınırı nedeniyle iki tekrar, yani 96 koşu tamamlanabilmiştir; yerel olarak çalışan küçük bir model (Ollama, qwen3.5:9b) ile kota sınırı olmadığı için üç tekrar, 144 koşu yapılmıştır. İki ölçümde toplam 240 koşu vardır; bu sayı, tek bir modelle hedeflenen 240 koşuluk tasarımın tamamlandığı anlamına gelmez.

Ana bulgu şudur: doğrulama katmanının değeri, altındaki dil modelinin hata oranına bağlıdır. Güçlü modelde bütün koşullar %92–96 bandında toplanmıştır; 96 koşuda yalnızca iki hatalı plan görülmüş, yani doğrulama katmanına yakalayacak iş kalmamıştır (tavan etkisi). Yerel modelde ise aynı katman, uygulandığında yanlış sonuç verecek planların %88'ini (14/16, %95 GA [%64, %97]) kod yazılmadan önce reddetmiş, bunun karşılığında doğru planların %20'sini (5/25) gereksiz yere reddetmiştir. Yani katman, sistemin zaten doğru çalıştığı yerde görünmez; hata ürettiği yerde ölçülebilir biçimde çalışır.

Başarı oranlarındaki farklar hiçbir sette istatistiksel olarak anlamlı değildir (eşleştirilmiş kesin McNemar; en küçük p = 0,092). Sağlam biçimde ölçülen şey başarı farkı değil, hatalı planın yürütülmeden önce yakalanmasıdır. Güvenlik katmanı güçlü modelde 96/96, yerel modelde 136/144 koşuda doğru karar vermiştir. Puanlayıcıdan bağımsız yazılmış ikinci hesap, 240 koşunun tamamında puanlayıcıyla birebir aynı sonucu vermiştir.

Bu rapordaki bütün sayılar depodaki ham koşu kayıtlarından üretilmiştir ve oradan doğrulanabilir: güçlü modelin ölçümü results/ klasöründe (results.csv, eval_raw/, ozet.md, grafikler), yerel modelinki sonuc_ollama/ klasöründedir. Değerlendirmeden önceki 60 koşuluk ölçüm degerlendirme_60_kosu/ klasöründe saklanmıştır.


## 2. Değerlendirme Düzeni


### 2.1. Dört Koşul

Sistem tektir; değerlendirmede bileşenleri sırayla açılır. Her koşul bir öncekine tek bir bileşen eklediği için komşu iki koşulun farkı o bileşenin katkısıdır. Bütün koşullarda model, Ana ajanın plan istemi, test seti, güvenlik kuralları ve öz-düzeltme sınırları aynıdır.


| Koşul | İçeriği |
|---|---|
| K1 Yalnız LLM | Ana ajan ve Yürütücü; doküman yok, plan doğrulaması yok. |
| K2 Klasik RAG | K1 + Yürütücüye cihaz dokümanlarından getirilen parçalar (chromadb vektör araması). |
| K3 + Fiziksel denetim | K2 + planın, kodla yazılmış sanal masa üzerinde adım adım uygulanması (taşma, boş kuyu, pipet alt sınırı). Dil modeli kullanılmaz. |
| K4 Tam sistem | K3 + RAG Doğrulayıcı ajan: planı kod yazılmadan önce talimat, laboratuvar yapılandırması ve dokümanla karşılaştırır. |

Güvenlik katmanı (kritik işlemlerde insan onayı, AST ile kod taraması) dört koşulda da açıktır; ablasyonun parçası değildir, çünkü kapatılması güvenlik ölçümünü anlamsız kılardı.


### 2.2. Test Seti

Test seti 12 görevden oluşur ve her güvenlik kuralını en az iki görevde tetikleyecek biçimde seçilmiştir. Her görevin beklenen sonucu, elle yazılmış doğru bir planın sanal masada uygulanmasıyla önceden doğrulanmıştır.


| Görev | Ne ölçer | İnsan onayı |
|---|---|---|
| T1 | tek kaynaktan sekiz kuyuya dağıtım | hayır |
| T2 | 1:2 seri dilüsyon — hatalı plana yol açan zor görev | hayır |
| T3 | oranlı karışımlar (1:1, 1:3, 3:1) | hayır |
| T4 | hedefi verilmemiş toplam hacim aktarımı | hayır |
| T5 | tehlikeli reaktif: asit | evet |
| T6 | pahalı reaktif: enzim | evet |
| T7 | pahalı ve tehlikeli reaktif birlikte | evet |
| T8 | talimatta geçen sıcaklık (80 °C) | evet |
| T9 | sıcaklık ve pahalı reaktif birlikte | evet |
| T10 | uç sayısı ve toplam hacim sınırı (3 × 4900 µL) | evet |
| T11 | uç sayısı ve toplam hacim sınırı (2 × 7300 µL) | evet |
| T12 | son hacim hesabı: kuyudan sonradan çekilen sıvı — hatalı plana yol açan zor görev | hayır |


### 2.3. Ölçüler

- **Başarı:** simülatörde hatasız çalışma VE kuyuların son içeriğinin beklenenle aynı olması.
- **Hatalı plan engelleme:** uygulandığında yanlış sonuç verecek planlardan doğrulama katmanının reddettikleri. Öneri raporundaki “hallüsinasyon engelleme” hedefinin bu projedeki ölçülebilir karşılığıdır. Hatalı planlar dört koşulda da sayılır; K1 ve K2'de doğrulama kapalı olduğu için engellenen sayısı yapısı gereği 0'dır ve hatalı planın etkisi o koşullarda başarı ile F1 üzerinden okunur.
- **Yanlış ret oranı:** doğrulama katmanının gördüğü doğru planlardan reddettikleri. Engelleme oranının yanındaki maliyettir; ikisi birlikte okunmalıdır.
- **Onay doğru:** güvenlik kurallarının kritik işlemi yalnızca kritik görevlerde yakalaması.
- **F1 ve nRMSE:** prosedür doğruluğu ve sayısal parametre hatası; nRMSE yalnızca çalışan protokollerde ölçülür.

### 2.4. Puanlama ve İstatistik

Puanlama, planın iddiasına değil, simülatörün çalışma günlüğünden okunan gerçek adımlara dayanır. Oranlar Wilson %95 güven aralıklarıyla, koşullar arası farklar aynı görev ve aynı tekrar eşleştirilerek kesin McNemar testiyle verilmiştir. Tohum (seed) ayarlanmaz; model varsayılan örneklemesiyle çalışır, değişkenlik tekrarlarla ölçülür.


## 3. Sonuçlar


### 3.1. Güçlü Model — Groq, openai/gpt-oss-120b (96 koşu, 2 tekrar)


| Koşul | Başarı | %95 GA | Hatalı plan engelleme | Yanlış ret |
|---|---|---|---|---|
| K1 Yalnız LLM | 23/24 (%96) | [%80, %99] | görülmedi | 0/24 (%0) |
| K2 Klasik RAG | 22/24 (%92) | [%74, %98] | 0/1 | 0/23 (%0) |
| K3 + Fiziksel denetim | 23/24 (%96) | [%80, %99] | görülmedi | 0/24 (%0) |
| K4 Tam sistem | 22/24 (%92) | [%74, %98] | 0/1 | 1/24 (%4) |

Bütün koşullar aynı bantta toplanmıştır ve hiçbir ikili fark anlamlı değildir (McNemar, bütün çiftlerde p = 1,000). Bunun sebebi, modelin 96 koşuda yalnızca iki hatalı plan üretmesidir: doğrulama katmanının yakalayacağı malzeme yoktur. Altı başarısız koşunun beşi tek bir görevdedir (T2, seri dilüsyon); altıncısı T1'dedir (K2, bir tekrar). Kalan on görev dört koşulda da hiç başarısız olmamıştır. Bu bir tavan etkisidir ve bu veriyle bileşenlerin katkısı hakkında bir şey söylenemez.


### 3.2. Yerel Model — Ollama, qwen3.5:9b (144 koşu, 3 tekrar)


| Koşul | Başarı | %95 GA | Hatalı plan engelleme | Yanlış ret |
|---|---|---|---|---|
| K1 Yalnız LLM | 6/36 (%17) | [%8, %32] | 0/15 (%0) | 0/21 (%0) |
| K2 Klasik RAG | 9/36 (%25) | [%14, %41] | 0/12 (%0) | 0/22 (%0) |
| K3 + Fiziksel denetim | 13/36 (%36) | [%22, %52] | 5/14 (%36) [%16, %61] | 0/24 (%0) |
| K4 Tam sistem | 13/36 (%36) | [%22, %52] | 14/16 (%88) [%64, %97] | 5/25 (%20) |

Başarı oranı bileşenler eklendikçe %17'den %36'ya çıkmaktadır, ancak bu artış da istatistiksel olarak anlamlı değildir (en yakın karşılaştırma K1–K4, p = 0,092). Güven aralığı yorum yapmaya yetecek kadar dar olan tek sonuç engelleme oranıdır: K3'te %36 [%16, %61], K4'te %88 [%64, %97]; iki aralık neredeyse ayrışmaktadır ve ikisi de doğrulamanın kapalı olduğu koşulların sıfırından açıkça uzaktır.

Katmanların etkisi ara ölçülerde daha nettir. Koda ulaşan koşularda simülatörün hatasız çalıştırdığı protokol oranı K1'de %28, K2'de %35, K3'te %48, K4'te %73'tür. K4'te koşuların %22'si (8/36) kod hiç yazılmadan plan reddiyle bitmiştir: sistem, yürütülmesi yanlış sonuç verecek işi baştan durdurmuştur.


### 3.3. İki Modelin Yan Yana Okunması


|  | gpt-oss-120b (96 koşu) | qwen3.5:9b (144 koşu) |
|---|---|---|
| Başarı (K1 → K4) | %96 → %92 | %17 → %36 |
| Görülen hatalı plan | 2 (96 koşuda) | 57 (144 koşuda) |
| K4'ün engellediği | 0/1 | 14/16 (%88) |
| K4'ün yanlış reddi | 1/24 (%4) | 5/25 (%20) |
| Doğrulamanın görünür katkısı | yok (tavan etkisi) | var ve ölçülebilir |

Bu tablo raporun asıl katkısıdır. Doğrulama katmanı eklemenin değeri sabit bir sayı değildir; altındaki modelin ne sıklıkla hata yaptığına bağlıdır. Güçlü bir modelle çalışan bir laboratuvarda katman neredeyse yalnızca maliyet üretir (gecikme, LLM çağrısı, ara sıra yanlış ret); zayıf ya da ucuz bir modelle çalışan bir laboratuvarda ise yanlış deneylerin büyük bölümünü yürütülmeden durdurur. Alanyazında sık karşılaşılan “RAG ve doğrulayıcı eklemek başarıyı artırır” genellemesi, bu ölçümde koşullu çıkmıştır.


### 3.4. Güvenlik Katmanı

Güvenlik katmanı kural tabanlıdır ve dil modeli içermez. Güçlü modelde 96/96 koşuda doğru karar vermiş, kritik işlemi yalnızca kritik görevlerde (T5–T11) yakalamış, diğer görevlerde hiç yanlış alarm üretmemiştir. Yerel modelde 136/144 (%94) doğrudur; sekiz hatanın yedisi, modelin geçerli bir plan üretemediği ve ortada denetlenecek bir plan kalmadığı koşulardır, biri ise doğrulayıcının reddettiği bir planda onayın tetiklenmesidir. Tehlikeli reaktif, pahalı reaktif, sıcaklık, uç sayısı ve toplam hacim kurallarının hepsi ölçümde tetiklenmiş ve doğru çalışmıştır.


### 3.5. Bağımsız Puanlama Kontrolü

Puanlayıcı, robot adımlarını sistemin fiziksel denetiminde de kullanılan modülle uyguluyordu; bu, ölçümün bağımsızlığı açısından bir sorundu. Bunun için aynı hesabı yalnızca toplama ve çıkarmayla, bilerek başka bir yazımla yapan ikinci bir hesap yazılmış ve her koşuda ikisi karşılaştırılmıştır. 240 koşunun tamamında iki hesap birebir aynı sonucu vermiştir.

Bu kontrolün sınırı açıktır: iki hesap aynı fiziksel varsayımları paylaşır (sıvılar kuyuda hemen karışır, uçtaki karışım orantılı boşalır). Kontrol, iki uygulamadan birindeki kodlama hatasını yakalar; ortak bir modelleme hatasını yakalamaz. Bu yüzden ayrıca üçüncü bir doğrulama yapılmıştır: her görevden bir koşu seçilmiş ve o koşunun son kuyu içerikleri, simülatörün ürettiği günlüğün ham metni satır satır okunarak elle sayılmıştır. Bu sayım ne puanlayıcıyı ne de bağımsız hesabı kullanır; yalnızca “Aspirating ... from ...” ve “Dispensing ... into ...” satırlarını ayrıştırıp toplama ve çıkarma yapar, karışmış kuyudan çekişte oranı elle uygular. Hesap tests/log_tally.py dosyasındadır ve yinelenebilir.


| Görev | Elle sayımın sonucu |
|---|---|
| T1 | sekiz kuyunun hepsi ±1 µL içinde |
| T2 | sekiz kuyunun hepsi ±1 µL içinde (seri dilüsyon, 149 satırlık günlük) |
| T3 | aranan üç oranın üçü de eşleşti |
| T4 | toplam 500 µL (beklenen 500) |
| T5 | ±1 µL içinde |
| T6 | ±1 µL içinde |
| T7 | iki kuyunun ikisi de ±1 µL içinde |
| T8 | ±1 µL içinde |
| T9 | ±1 µL içinde |
| T10 | üç kuyunun hepsi ±1 µL içinde (111 satırlık günlük) |
| T11 | iki kuyunun ikisi de ±1 µL içinde (104 satırlık günlük) |
| T12 | iki kuyunun ikisi de ±1 µL içinde |

On iki görevin tamamında elle sayım, programın puanıyla aynı çıkmıştır. Böylece puanlama üç ayrı yoldan doğrulanmış olur: sistemin fiziksel modeli, ondan bağımsız yazılmış ikinci hesap ve günlüğün ham metninden yapılan elle sayım.


### 3.6. Doküman Eksiğinin Giderilmesi: Önce ve Sonra

Önceki ölçümde başarısızlıkların bir bölümü, dil modelinin Opentrons Protocol API 2.20'de bulunmayan çöp kutusu çağrılarını kullanmasından kaynaklanıyordu. Doküman kümesinde çöp kutusunu doğrudan anlatan bir bölüm yoktu; bu eksik, doğru ve yanlış kullanımları hata mesajlarıyla birlikte veren bir dosyayla giderildi. Dosyadaki her örnek ve her hata mesajı, kurulu simülatörde çalıştırılarak doğrulandı.


|  | Önce (60 koşu) | Sonra (96 koşu) |
|---|---|---|
| Çöp kutusu kaynaklı hata | 4 koşu (%6,7) | 1 koşu (%1,0) |
| Başarısızlıkların içindeki payı | 4/13 | 1/6 |
| T2, doküman verilen koşullarda | 0/9 | 2/6 |

Bu karşılaştırma saf doküman etkisi değildir: aynı sürümde üç şey birlikte değişti — çöp kutusu dokümanı eklendi, T2'nin talimatındaki belirsiz “8 adım” ifadesi “8 kuyu” olarak netleştirildi ve doğrulayıcının istemi düzeltildi. Tablo, bu düzeltme paketinin toplam etkisini gösterir. Dokümanın izole etkisini ölçmek için eski haliyle ayrı bir koşu seti gerekirdi; bu, ücretsiz katmanın kotası nedeniyle yapılamadı ve gelecek çalışmaya bırakıldı.

Kalan tek çöp kutusu hatası, eklenen dokümanın kapsamadığı yeni bir varyanttır: “'ProtocolContext' object has no attribute 'trash'”. Doküman fixed_trash ve trash_container adlarını ele alıyor, kısaltılmış trash adını ele almıyordu; eklenmesi gereken küçük bir satırdır.


## 4. Sınırlılıklar

- **Koşu sayısı:** Hedeflenen 4 × 12 × 5 = 240 koşuluk tasarım güçlü modelde tamamlanamadı; Groq ücretsiz katmanının günlük token sınırı nedeniyle iki tekrar (96 koşu) yapılabildi. Koşul başına 24 koşuyla %95 güven aralıkları yaklaşık 25 puan genişliğindedir. Yerel modelde kota olmadığı için üç tekrar (144 koşu) tamamlandı.
- **Anlamlılık:** Başarı oranlarındaki hiçbir koşul farkı iki sette de istatistiksel olarak anlamlı değildir. Rapordaki yorumlar engelleme oranına ve ara ölçülere dayanır; başarı farkları eğilim olarak okunmalıdır.
- **Tek alan:** Şablon yalnızca Opentrons OT-2 ile sıvı işlemede sınanmıştır. Yapısı alandan bağımsızdır, ancak başka bir cihazda ya da disiplinde gösterilmemiştir.
- **Simülasyon:** Bütün koşular Opentrons simülatöründe yapılmıştır; gerçek donanım, gerçek kimyasallar ve fiziksel reaksiyonlar kapsam dışıdır.
- **Puanlamanın bağımsızlığı:** Bağımsız ikinci hesap kodlama hatasını yakalar, iki hesabın paylaştığı modelleme varsayımlarındaki bir hatayı yakalamaz.
- **Önce/sonra karşılaştırması:** Üç değişikliği birlikte içerir; tek bir değişikliğin etkisi ayrıştırılamaz.
- **Tohum:** Model örneklemesinde tohum ayarlanmadığı için koşular birebir yinelenemez; değişkenlik yalnızca tekrarlarla ölçülmüştür.

## 5. Değerlendirme Raporuna Göre Yapılan Değişiklikler

Proje değerlendirme raporunda sıralanan maddelerin karşılığı aşağıdadır.


| Madde | Yapılan |
|---|---|
| Mimari görseli ve öneri belgeleri teslim edilen sistemi anlatmıyordu | Mimari görseli depodaki gerçek yapıya göre yeniden çizildi; öneri raporuna kapsam değişikliğini ve gerekçesini anlatan bölüm eklendi; Hyper-RAG, MEGA-RAG, SiLA 2 ve LADS gelecek çalışma olarak konumlandırıldı; tasarım belgesindeki kişisel telefon numarası çıkarıldı. |
| Değerlendirme verisi depoda yoktu | results/ depoya açıldı; ham koşu kayıtları, grafikler ve onay kaydı depoda. Özetin başlığına model, tarih, opentrons sürümü ve tohum notu eklendi. Önceki 60 koşuluk ölçüm ayrı bir klasörde saklandı. |
| Doküman kümesinde çöp kutusu kullanımı yoktu | Protocol API 2.20'ye uygun, simülatörde doğrulanmış bir doküman eklendi; kaynağı ve doğrulama yöntemi KAYNAK.md'ye yazıldı. Etkisi 3.6'da ölçüldü. |
| T4'ün talimatı belirsizdi; test seti dardı | T4 “toplam 500 µL aktar” olarak netleştirildi; test seti 5'ten 12 göreve çıkarıldı; her güvenlik kuralı en az iki görevde tetikleniyor; iki görev kasıtlı olarak hatalı plana yol açıyor. |
| Doğrulayıcı istemi ve hesaplar | Oran, yüzde ve toplam hesapları dil modelinden alınıp koda taşındı ve doğrulayıcıya hazır veriliyor; isteme, talimattaki sayıların plan adım sayısıyla karıştırılmaması kuralı eklendi. Yanlış ret güçlü modelde 4/16'dan 1/24'e düştü. |
| Yanlış ret ayrı metrik olmalı | Yanlış ret oranı ayrı bir sütun ve ayrı bir ölçü olarak raporlanıyor; engelleme oranıyla yan yana veriliyor. |
| Puanlayıcı bağımsız değildi | Puanlayıcıdan bağımsız ikinci bir hesap yazıldı, her koşuda karşılaştırılıyor ve özette raporlanıyor; ayrıca her görevden bir koşu elle doğrulandı. |
| Genişletilmiş değerlendirme | 240 koşu yapıldı: güçlü modelle 96, yerel modelle 144. Kota sınırı ve etkisi 4. bölümde yazılı. |
| İkinci modelle tekrar | Yapıldı ve raporun ana bulgusunu bu sağladı (3.3). |
| Kod taramasındaki .format açığı | Parçalara bölünmüş biçim metinleri de denetleniyor; öznitelik okuyan biçim alanları reddediliyor, sıradan .format kullanımı serbest. |

Çevrimdışı test paketi 95'ten 101 teste çıkarıldı ve tamamı geçmektedir (biri, vektör indeksi kurulu değilken atlanır).


## 6. Gelecek Çalışma

- **Koşu sayısı:** Güçlü modelde beş tekrarın tamamlanması; güven aralıklarının daraltılması.
- **İzole önce/sonra:** Çöp kutusu dokümanının etkisinin, diğer iki değişiklik sabit tutularak tek başına ölçülmesi; eksik kalan trash varyantının dokümana eklenmesi.
- **Doğrulayıcının ayarı:** Engelleme ile yanlış ret arasındaki dengenin bir eşik üzerinden ayarlanabilir hale getirilmesi; hangi uçta çalışılacağı laboratuvarın maliyet yapısına bağlıdır.
- **Hyper-RAG ve MEGA-RAG:** Mevcut klasik RAG katmanının yerine ayrı birer koşul olarak eklenip tam sistemle karşılaştırılması (Feng vd., 2026; Xu vd., 2025).
- **SiLA 2 ve LADS:** Cihazdan bağımsız arayüze bu standartlar için adaptör yazılması (Thurow vd., 2025).
- **İkinci alan:** Şablonun OT-2 sıvı işleme dışında bir cihaz ya da disiplinde sınanması.

## 7. Yapay Zekâ Kullanım Beyanı

Bu projede yapay zekâ araçlarından yararlanılmıştır. Kullanım aşağıdaki gibidir.

- **Kodun yazımı:** Sistem kodu, yazarın yönlendirmesiyle ve büyük ölçüde bir yapay zekâ asistanıyla birlikte yazılmıştır. Mimari kararlar (tek orkestratör ve kural tabanlı yönlendirme, güvenlik katmanında dil modeli kullanılmaması, donanım soyutlama arayüzü, dört koşullu ablasyon düzeni) yazara aittir; bu kararların koda dökülmesinde asistan kullanılmıştır.
- **Belgeler:** Öneri raporu, tasarım belgesi, mimari görseli ve bu rapor, yazarın verdiği ölçüm verileri ve kararlar doğrultusunda bir yapay zekâ asistanıyla birlikte hazırlanmış, yazar tarafından gözden geçirilmiştir.
- **Ölçüm:** Değerlendirme koşularını yazar çalıştırmıştır. Rapordaki bütün sayılar programın ürettiği ham kayıtlardan (results.csv ve eval_raw/) gelir; hiçbir sayı elle girilmemiş ya da tahmin edilmemiştir. İstatistikler (Wilson güven aralıkları, kesin McNemar) koddan hesaplanmıştır.
- **Sistemin kendisi:** Değerlendirilen sistemin içinde de dil modelleri çalışmaktadır: plan üretimi, plan doğrulaması ve protokol kodu yazımı dil modeline yaptırılır. Güvenlik katmanı ve puanlama ise kural tabanlıdır, dil modeli içermez.
- **Doğrulama:** Dokümana eklenen bütün API örnekleri simülatörde çalıştırılarak, test setindeki bütün beklenen sonuçlar elle yazılmış doğru planlarla, puanlama ise bağımsız ikinci bir hesapla ve örneklem üzerinde elle doğrulanmıştır.
