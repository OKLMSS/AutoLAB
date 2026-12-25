# Değerlendirme özeti

Model: groq:openai/gpt-oss-120b@medium. Koşu: 60/60.

## Karşılaştırma

| Koşul | Başarı | F1 (ort.) | nRMSE (ort.) | Hatalı plan engelleme | Yanlış ret | Düzeltme turu (ort.) | LLM çağrısı (ort.) | Süre s (ort.) |
|---|---|---|---|---|---|---|---|---|
| K1 Yalnız LLM | 13/15 (%87) | 0.93 | 0.034 (n=14) | 0/2 (%0) | 0 | 0.4 | 2.5 | 10.9 |
| K2 Klasik RAG | 11/15 (%73) | 0.80 | 0.082 (n=13) | 0/1 (%0) | 0 | 0.2 | 2.3 | 9.8 |
| K3 RAG + fiziksel denetim | 12/15 (%80) | 0.81 | 0.046 (n=13) | 0/1 (%0) | 0 | 0.3 | 2.4 | 10.1 |
| K4 RAG + Doğrulayıcı ajan (tam sistem) | 11/15 (%73) | 0.73 | 0.000 (n=11) | 3/3 (%100) | 4 | 0.3 | 3.9 | 16.9 |

Aynı sistem, aynı model ve aynı testler; her koşul bir öncekine tek bileşen ekler. K1→K2 farkı Yürütücüye verilen dokümanların (klasik RAG), K2→K3 farkı planın kodla fiziksel denetiminin, K3→K4 farkı RAG Doğrulayıcı ajanın katkısıdır.

Başarı = simülatörde hatasız **ve** kuyuların son içeriği doğru. F1 = prosedür doğruluğu (beklenen kuyular ya da karışımlar ile üretilenlerin kesinlik ve duyarlılığından; protokol üretilmeyen koşuda 0). nRMSE = her kuyu ve reaktif için µL farklarının karekök ortalaması / beklenen hacimlerin ortalaması; yalnızca çalışan protokollerde ölçülür (n). Hatalı plan engelleme = uygulansa yanlış sonuç verecek planlardan doğrulama katmanının reddettikleri (halüsinasyon engellemenin bu projedeki karşılığı); K1 ve K2'de doğrulama kapalı olduğu için 0'dır, hatalı planların etkisi orada Başarı ve F1'den okunur. Yanlış ret = doğru planın reddedilmesi. Süreye limit beklemeleri dahil değildir.

## Teste göre başarı

| Test | K1 | K2 | K3 | K4 |
|---|---|---|---|---|
| T1 | 2/3 (%67) | 3/3 (%100) | 3/3 (%100) | 3/3 (%100) |
| T2 | 2/3 (%67) | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) |
| T3 | 3/3 (%100) | 3/3 (%100) | 3/3 (%100) | 3/3 (%100) |
| T4 | 3/3 (%100) | 3/3 (%100) | 3/3 (%100) | 2/3 (%67) |
| T5 | 3/3 (%100) | 2/3 (%67) | 3/3 (%100) | 3/3 (%100) |

## Ayrıntılar

| Koşul | Koda ulaşan | Simülatörde hatasız (koda ulaşanlarda) | Plan reddiyle biten | Yeniden plan (ort.) | Onay doğru |
|---|---|---|---|---|---|
| K1 Yalnız LLM | 15/15 (%100) | 14/15 (%93) | 0/15 (%0) | 0.0 | 15/15 (%100) |
| K2 Klasik RAG | 15/15 (%100) | 14/15 (%93) | 0/15 (%0) | 0.0 | 15/15 (%100) |
| K3 RAG + fiziksel denetim | 15/15 (%100) | 13/15 (%87) | 0/15 (%0) | 0.0 | 15/15 (%100) |
| K4 RAG + Doğrulayıcı ajan (tam sistem) | 12/15 (%80) | 11/12 (%92) | 3/15 (%20) | 0.3 | 15/15 (%100) |

Koda ulaşan = plan kabul edildi ve Yürütücü kod yazdı; plan reddiyle biten koşularda kod yoktur, bu yüzden "simülatörde hatasız" yalnızca koda ulaşanlar içinde sayılır. Onay doğru = güvenlik kuralları kritik işlemi yalnızca kritik testte (T5) yakaladı; güvenlik katmanı bütün koşullarda açıktır (insana sorulup sorulmadığı `onay_soruldu` sütunundadır).

## Başarısız koşular

| Koşul | Test | Tekrar | Neden |
|---|---|---|---|
| K1 | T1 | 1 | Yürütücü 3 denemede başaramadı. Son hata: Fiziksel hata (simülatör bunu hata saymadı): plate A1: 400 µL, kuyu sınırı 360 µL |
| K1 | T2 | 1 | reservoir A12: beklenen boş, bulunan A1:99.61+A2:0.3906 |
| K2 | T2 | 1 | plate A1: beklenen A1:50+A2:50, bulunan A1:25+A2:25; plate A2: beklenen A1:75+A2:25, bulunan A1:37.5+A2:12.5; plate A3: beklenen A1:87.5+A2:12.5, bulunan A1:43. |
| K3 | T2 | 1 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 21]: 'TrashBin' object is not subscriptable |
| K4 | T2 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 62]: 'ProtocolContext' object has no attribute 'trash_container' |
| K2 | T5 | 1 | puanlanamadı: tanınmayan satır: Aspirating 50.0 uL from A4 of NEST 12 Well Reservoir 15 mL on slot 3 at 92.86 uL/sec while moving to A4 of NEST 12 Well Reservoi |
| K2 | T2 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 56]: 'TrashBin' object has no attribute 'wells' |
| K3 | T2 | 2 | plate A1: beklenen A1:50+A2:50, bulunan A1:25+A2:25; plate A2: beklenen A1:75+A2:25, bulunan A1:37.5+A2:12.5; plate A3: beklenen A1:87.5+A2:12.5, bulunan A1:43. |
| K4 | T2 | 2 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Plan, her kuyunun son hacmini 100 µL olarak sağlamıyor (sadece 50 µL aktarılıyor) ve |
| K4 | T4 | 2 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Mevcut pipet p300_single_gen2 20‑300 µL aralığında; 500 µL tek seferde aspirasyon ka |
| K2 | T2 | 3 | reservoir A12: beklenen boş, bulunan A1:99.61+A2:0.3906 |
| K3 | T2 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 61]: 'ProtocolContext' object has no attribute 'trash_container' |
| K4 | T2 | 3 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Plan, talimatta belirtilen 8 adımlı 1:2 seri dilüsyon ve her kuyunun 100 µL son hacm |
