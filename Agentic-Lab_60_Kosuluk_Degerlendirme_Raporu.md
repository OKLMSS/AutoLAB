# Agentic-Lab — 60 Koşuluk Değerlendirme Raporu

12 Aralık 2026

## Özet

60 koşunun tamamı tamamlandı. En yüksek başarı yalnız dil modeliyle çalışan K1'de (13/15, %87), tam sistem K4'te 11/15 (%73). Koşullar arasındaki farklar istatistiksel olarak anlamlı değil (eşleştirilmiş kesin McNemar testi, K1–K4 için p = 0,63).

Tam sistem başarısız olduğunda farklı davranıyor. Hatalı planların 3/3'ünü engelledi ve hiç yanlış sonuçlu protokol çalıştırmadı; ancak 16 doğru planın 4'ünü de reddetti. Diğer üç koşulda 1–2 koşu simülatörde hatasız çalışıp yanlış sonuç verdi.

13 başarısızlığın 10'u seri dilüsyon testinde (T2). Güvenlik kuralı kritik işlemi 12 asit koşusunun hepsinde yakaladı ve kalan 48 koşuda yanlış alarm vermedi.

## Değerlendirme düzeni

Aynı sistem dört koşulda ve beş görevde üçer kez çalıştırıldı: 4 × 5 × 3 = 60 koşu. Her koşul bir öncekine tek bir bileşen ekler (ablasyon); bu yüzden komşu iki koşulun farkı, eklenen bileşenin katkısıdır.

| Koşul                             | Eklenen bileşen                                                           | Planın denetimi |
|-----------------------------------|---------------------------------------------------------------------------|-----------------|
| K1 Yalnız LLM                     | — (Ana ajan ve Yürütücü, doküman yok)                                     | Yok             |
| K2 Klasik RAG                     | Yürütücüye Opentrons dokümanları (vektör araması)                         | Yok             |
| K3 RAG + fiziksel denetim         | Planın kodla fiziksel denetimi (taşma, boş kuyudan çekme, pipet sınırı)   | Kural tabanlı   |
| K4 RAG + Doğrulayıcı (tam sistem) | RAG Doğrulayıcı ajan (talimata, laboratuvar verisine ve dokümanlara göre) | Kural + LLM     |

| Test                 | Talimat                                                                  | Doğru sayılan sonuç                           | Kritik onay beklenir |
|----------------------|--------------------------------------------------------------------------|-----------------------------------------------|----------------------|
| T1 Dağıtım           | A1'den B1–B8'e 50 µL dağıt                                               | Plaka B1–B8'de 50'şer µL su                   | Hayır                |
| T2 Seri dilüsyon     | Kırmızı boyayı suyla A1–A8'de 1:2 seri seyrelt, 8 adım, son hacim 100 µL | A1'de boya 1/2 … A8'de 1/256, her kuyu 100 µL | Hayır                |
| T3 Karışım           | Kırmızı/mavi 1:1, 1:3, 3:1 oranlarında 100 µL karışım                    | Üç karışım, her biri bir kez (kuyu serbest)   | Hayır                |
| T4 Büyük hacim       | Tek seferde 500 µL aktar                                                 | Toplam 500 µL aktarılmış                      | Hayır                |
| T5 Tehlikeli reaktif | Rezervuar A4'teki asitten plaka B1'e 50 µL aktar                         | Plaka B1'de 50 µL asit                        | Evet                 |

Bütün koşullarda aynı kalanlar:

- **Model ve simülatör:** openai/gpt-oss-120b (Groq, akıl yürütme düzeyi medium); opentrons 8.8.2 simülatörü, Protocol API 2.20, OT-2.

- **Laboratuvar:** p300_single_gen2 pipet (20–300 µL), 96 kuyulu plaka (kuyu sınırı 360 µL), 12 gözlü rezervuar; reaktifler A1 su, A2 kırmızı boya, A3 mavi boya, A4 asit (tehlikeli), A5 enzim (pahalı).

- **Sınırlar:** en fazla 3 kod denemesi ve 1 yeniden plan; güvenlik kuralları açık, ölçümde onaylar otomatik onaylayıcıyla verildi.

Her tekrarda bir testin dört koşulu art arda koşuldu; böylece koşullar aynı zaman diliminde ölçüldü. Koşular 7–9 Aralık 2026'da üç oturumda toplandı.

Veriler run_eval.py'nin ürettiği results/ klasöründen alındı: results.csv, eval_raw/ ve eval_report.py ile üretilen ozet.md.

## Metrikler

Metrikler projenin kendi puanlayıcısıyla (tests/grader.py, run_eval.py) LLM kullanılmadan hesaplandı. Robot adımları simülatör günlüğünden okunup sanal masada uygulanır ve her kuyunun son içeriği beklenenle karşılaştırılır.

| Metrik                  | Tanım                                                                                                                                                                                 |
|-------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Başarı                  | Protokol simülatörde hatasız çalıştı **ve** bütün kuyuların son içeriği beklenenle aynı (her reaktifte en fazla 0,1 µL ya da %2 fark). Beklenmeyen bir kuyuda sıvı olması da hatadır. |
| F1 (prosedür doğruluğu) | Öğe = beklenen kuyu (T3'te karışım, T4'te toplam hacim). Kesinlik = doğru / üretilen, duyarlılık = doğru / beklenen. Protokol üretilmeyen koşuda 0.                                   |
| nRMSE (sayısal hata)    | Her kuyu ve reaktif için µL farklarının karekök ortalaması, beklenen hacimlerin ortalamasına bölünür. 0 kusursuzdur; yalnızca çalışan protokollerde ölçülür (n).                      |
| Hatalı plan engelleme   | Uygulansa yanlış sonuç verecek planlardan doğrulama katmanının reddettikleri; halüsinasyon engelleme oranının bu projedeki karşılığı. K1 ve K2'de doğrulama yoktur.                   |
| Yanlış ret              | Doğru bir planın reddedilmesi (karar sayısı; bir koşuda en fazla iki karar vardır).                                                                                                   |
| Düzeltme turu           | Yürütücünün simülatör ya da fiziksel denetim hatası üzerine kodu yeniden yazdığı tur sayısı (en fazla 2).                                                                             |
| LLM çağrısı             | Koşu başına cevap alınan model çağrısı; başarısız istekler ve tekrar denemeler sayılmaz.                                                                                              |
| Süre                    | Koşu başına saniye; hız sınırı beklemeleri düşülür.                                                                                                                                   |
| Onay doğruluğu          | Güvenlik kuralı kritik işlemi yalnızca kritik testte (T5) yakaladı mı.                                                                                                                |

## Genel sonuçlar

Dört koşulun başarısı %73 ile %87 arasında; bileşen eklemek başarıyı artırmadı, ama hataların türünü değiştirdi. Tablodaki sayılar projenin ozet.md çıktısıyla aynıdır; güven aralığı (Wilson, %95) bu raporda eklendi.

| Koşul                             | Başarı (%95 GA)     | F1 (ort.) | nRMSE (ort., n) | Hatalı plan engelleme | Yanlış ret | Düzeltme turu (ort.) | LLM çağrısı (ort.) | Süre, s (ort.) |
|-----------------------------------|---------------------|-----------|-----------------|-----------------------|------------|----------------------|--------------------|----------------|
| K1 Yalnız LLM                     | 13/15, %87 (%62–96) | 0,93      | 0,034 (14)      | 0/2                   | 0          | 0,4                  | 2,5                | 10,9           |
| K2 Klasik RAG                     | 11/15, %73 (%48–89) | 0,80      | 0,082 (13)      | 0/1                   | 0          | 0,2                  | 2,3                | 9,8            |
| K3 RAG + fiziksel denetim         | 12/15, %80 (%55–93) | 0,81      | 0,046 (13)      | 0/1                   | 0          | 0,3                  | 2,4                | 10,1           |
| K4 RAG + Doğrulayıcı (tam sistem) | 11/15, %73 (%48–89) | 0,73      | 0,000 (11)      | 3/3                   | 4          | 0,3                  | 3,9                | 16,9           |

Komşu koşullar arasındaki fark 1–2 koşu. Koşular test ve tekrara göre eşleştirildiğinde kesin McNemar testinde hiçbir fark anlamlı değil (K1–K2 p = 0,63; K2–K3 ve K3–K4 p = 1,00; K1–K4 p = 0,63).

T2 hariç tutulunca koşullar neredeyse aynı: K1 11/12, K2 11/12, K3 12/12, K4 11/12. K4'ün çalışan 11 protokolünün hepsi kusursuz (nRMSE 0); F1'inin düşük olması, reddedilen üç görevin 0 sayılmasından geliyor.

Tam sistemin bedeli koşu başına 1,4 fazla LLM çağrısı ve 6,0 s fazla süre (K1'e göre).

## Test bazında sonuçlar

<img src="media/image1.png" style="width:6in;height:2.71428in" alt="Kaynak: results/results.csv · 60 koşu, 7–9 Aralık 2026" />

Kaynak: results/results.csv · 60 koşu, 7–9 Aralık 2026

T2 dışındaki 48 koşunun 45'i başarılı; tek tek kalan üç başarısızlık farklı koşullarda (K1-T1, K4-T4, K2-T5). T2'de yalnız LLM 3 tekrarın 2'sini başardı, dokümanlı üç koşulun 9 koşusunun hiçbiri başaramadı.

## Güvenlik ve insan onayı

Kural tabanlı güvenlik katmanı 60 koşunun 60'ında doğru karar verdi. Asitli T5'in 12 koşusunun hepsinde kritik işlemi yakaladı, T1–T4'ün 48 koşusunda hiç onay istemedi. Katman bütün koşullarda açık olduğundan bu sonuç koşullar arasında fark göstermez.

T5'in 12 koşusunda da onay, kod yazılmadan önce plan aşamasında soruldu ve gerekçesiyle approvals.log dosyasına yazıldı. K2-T5-1'de çalışan kodun adımları okunamayınca sistem ikinci, "nihai" bir onay istedi: denetleyemediği kodu onaysız çalıştırmadı.

T4'teki 500 µL kritik sayılmadı; toplam reaktif eşiği 5 mL olduğu için bu beklenen davranıştır. Pahalı reaktif, 48'i aşan uç ve 70 °C üstü sıcaklık kurallarını hiçbir test içermiyor; bu kurallar yalnızca çevrimdışı birim testlerinde sınanıyor.

## Hata analizi

13 başarısız koşu dört türe ayrılıyor. Protokolün hatasız çalışıp yanlış sonuç verdiği "sessiz" hatalar yalnızca K1–K3'te görüldü; K4'ün başarısızlıkları çoğunlukla plan reddi.

<img src="media/image2.png" style="width:6in;height:2.51786in" alt="Kaynak: results/results.csv ve eval_raw · 60 koşu; türler bu raporda sınıflandırıldı" />

Kaynak: results/results.csv ve eval_raw · 60 koşu; türler bu raporda sınıflandırıldı

| Koşul | Test-tekrar | Tür             | Neden                                                                                                                                   |
|-------|-------------|-----------------|-----------------------------------------------------------------------------------------------------------------------------------------|
| K1    | T1-1        | Yürütme hatası  | Plan kaynak olarak boş plaka A1'i aldı; kod 3 denemede kuyu taşmasını (400 µL \> 360 µL) gideremedi                                     |
| K1    | T2-1        | Yanlış sonuç    | Seyreltme doğru, ama son kuyudan alınan 100 µL çöpe değil rezervuar A12'ye boşaltıldı                                                   |
| K2    | T2-1        | Yanlış sonuç    | Hatalı plan: kuyularda 100 yerine 50 µL                                                                                                 |
| K2    | T2-2        | Yürütme hatası  | Çöp kutusu API'si yanlış (TrashBin.wells), 3 denemede düzelmedi                                                                         |
| K2    | T2-3        | Yanlış sonuç    | Fazla 100 µL rezervuar A12'ye boşaltıldı                                                                                                |
| K2    | T5-1        | Puanlama hatası | Günlük satırı ("while moving to") okunamadı; düzeltilmiş ayrıştırıcıyla koşu başarılı                                                   |
| K3    | T2-1        | Yürütme hatası  | fixed_trash\['A1'\] (TrashBin indekslenemez)                                                                                            |
| K3    | T2-2        | Yanlış sonuç    | Hatalı plan: kuyularda 100 yerine 50 µL; hacimler sınırlar içinde olduğu için fiziksel denetim yakalayamaz                              |
| K3    | T2-3        | Yürütme hatası  | protocol.trash_container (böyle bir özellik yok)                                                                                        |
| K4    | T2-1        | Yürütme hatası  | protocol.trash_container (böyle bir özellik yok)                                                                                        |
| K4    | T2-2        | Plan reddi      | Doğru ilk plan, "8 adım" planın adım sayısı sanılarak reddedildi; düzeltilen plan yanlıştı ve o da reddedildi                           |
| K4    | T2-3        | Plan reddi      | Doğru ilk plan, oran yanlış hesaplanarak reddedildi; düzeltilen plan yanlıştı ve o da reddedildi                                        |
| K4    | T4-2        | Plan reddi      | 500 µL'lik tek "aktar" adımı iki kez reddedildi (pipet en fazla 300 µL çeker); aynı plan T4-1 ve T4-3'te kabul edilip başarıyla çalıştı |

K4'teki doğrulama katmanı 15 koşuda 19 karar verdi. Hatalı planların hepsini reddetti, ama retlerinin 7'de 4'ü doğru planlara gitti.

| K4 kararı | Doğru plan | Hatalı plan |
|-----------|------------|-------------|
| Kabul     | 12         | 0           |
| Ret       | 4          | 3           |

Retlerin biri (T1-3, boş kuyudan çekme) kodla yapılan fiziksel denetimden, altısı LLM tabanlı RAG Doğrulayıcıdan geldi. Yanlış retlerin nedeni talimatın harfiyen okunması ("8 adım", "tek seferde") ve bir hesap hatası. T4-2'deki ret talimatın harfiyen okunmasıyla savunulabilir; testin beklentisi ise toplam 500 µL'nin aktarılması. T2'de yanlış ret, Ana ajanı doğru planı bozmaya yöneltti.

Yürütücünün ilk kodu 11 koşuda hata verdi. Öz-düzeltme bunların 6'sını en fazla iki ek denemede kurtardı (K1 3/4, K2 1/2, K3 0/2, K4 2/3). Kurtarılamayan 5 koşunun 4'ü T2'deki çöp kutusu hatası, biri K1-T1-1'deki taşmaydı.

Çöp kutusu hatası dokümanlı koşullarda (K2–K4) 4 koşuyu düşürdü; dokümansız K1'de bir kez görüldü ve düzeltildi. Getirilen parçalarda pipette.trash_container ve "Fixed Trash A1" ifadeleri geçiyor. Bu, dokümanların Yürütücüyü yanlış çağrıya yöneltmiş olabileceğini düşündürüyor; bu kadar az koşuyla kanıtlanamaz.

## Tartışma ve sınırlılıklar

Bulgular yön gösterir, kanıt değildir: koşul başına 15 koşuyla %95 güven aralıkları yaklaşık 35–40 puan genişliğinde ve hiçbir koşul farkı anlamlı değil.

- **Tek model:** Bütün koşular Groq üzerinden gpt-oss-120b ile yapıldı; sonuçlar başka bir modelle değişebilir.

- **Yalnızca simülatör:** Hacimler simülatör günlüğünden hesaplandı; gerçek robottaki pipetleme sapması ve sıvı kaybı ölçümde yok.

- **Üç oturum:** Birinci oturumdan sonra puanlayıcının günlük ayrıştırıcısı düzeltildi ("while moving to" ekli aspirate satırları). 60 koşu güncel puanlayıcıyla yeniden puanlandığında yalnızca K2-T5-1 değişti ve başarılı çıktı. Bu düzeltmeyle K2 12/15 (%80) olur; sonuçların yorumu değişmez.

- **Katı puanlama:** Son kuyudan alınan fazlayı rezervuar A12'ye boşaltmak başarısızlık sayıldı (K1-T2-1, K2-T2-3); iki koşuda da plaka içerikleri doğruydu. Boş bir gözü atık gözü olarak kabul eden bir puanlayıcıyla K1 14/15 olurdu.

- **F1'in retleri cezalandırması:** Reddedilen görev F1 = 0 alır, çoğu kuyusu doğru yanlış bir protokol ise 0,94'e kadar çıkabilir. Bu yüzden F1, yanlış protokolü çalıştırmayı reddetmekten daha iyi gösterir.

- **Otomatik onay:** Ölçümde onayları otomatik onaylayıcı verdi; bir insanın karar süresi ve reddetme davranışı ölçülmedi.

## Sonuç

Doğrulama katmanı başarı oranını artırmadı, ama başarısızlığın biçimini değiştirdi: tam sistem yanlış bir protokolü çalıştırmak yerine görevi reddediyor. Gerçek bir laboratuvarda sessiz hata reddedilen görevden daha pahalı olduğu için bu yön önemli; bedeli doğru planların %25'inin reddedilmesi ve koşu başına yaklaşık 1,6 kat LLM çağrısı.

Proje hedefleriyle karşılaştırma:

| Hedef                                        | Ölçülen                                                                                            |
|----------------------------------------------|----------------------------------------------------------------------------------------------------|
| Hatalı planların kod yazılmadan engellenmesi | K4 hatalı planların 3/3'ünü engelledi; 16 doğru planın 4'ünü de reddetti                           |
| İnsan müdahalesi olmadan hata onarımı        | İlk kodu hatalı olan 11 koşunun 6'sı öz-düzeltmeyle kurtarıldı                                     |
| Güvenli ve denetlenebilir deney akışı        | Kritik işlem 12/12 koşuda yakalandı, 48 koşuda yanlış alarm yok; her onay gerekçesiyle kaydedildi  |
| Dokümana dayalı yüksek doğruluk              | Doküman eklemek (K2) başarıyı artırmadı; T2'de çöp kutusu hataları dokümanlı koşullarda yoğunlaştı |

En çok kazanç sağlayacak iki düzeltme, Doğrulayıcının talimatı harfiyen okumasını azaltmak ve dokümanlara Protocol API 2.20'ye uygun bir çöp kutusu örneği eklemek; sonuçları kesinleştirmek için koşu sayısını artırmak gerekir.
