# Değerlendirme özeti

- **Model:** groq:openai/gpt-oss-120b@medium
- **Koşu:** 96/240
- **Test seti:** 12 görev (T1, T10, T11, T12, T2, T3, T4, T5, T6, T7, T8, T9)
- **Tarih:** 2026-12-23 – 2026-12-25
- **opentrons:** 8.8.2  ·  **Python:** 3.12
- **Tohum (seed):** ayarlanmaz; model varsayılan örneklemesiyle çalışır, bu yüzden koşular birebir yinelenmez. Değişkenlik tekrarlarla ölçülür.

> **EKSİK VERİ:** 144 koşu henüz yapılmadı; sonuç çıkarma.

## Karşılaştırma

| Koşul | Başarı | F1 (ort.) | nRMSE (ort.) | Hatalı plan engelleme | Yanlış ret | Düzeltme turu (ort.) | LLM çağrısı (ort.) | Süre s (ort.) |
|---|---|---|---|---|---|---|---|---|
| K1 Yalnız LLM | 23/24 (%96) | 0.99 | 0.021 | - | 0/24 (%0) | 0.2 | 2.2 | 5.3 |
| K2 Klasik RAG | 22/24 (%92) | 0.92 | 0.000 (n=22) | 0/1 (%0) | 0/23 (%0) | 0.2 | 2.3 | 6.3 |
| K3 RAG + fiziksel denetim | 23/24 (%96) | 0.99 | 0.021 | - | 0/24 (%0) | 0.1 | 2.2 | 5.8 |
| K4 RAG + Doğrulayıcı ajan (tam sistem) | 22/24 (%92) | 0.92 | 0.026 (n=23) | 0/1 (%0) | 1/24 (%4) | 0.1 | 3.2 | 8.3 |

Aynı sistem, aynı model ve aynı testler; her koşul bir öncekine tek bileşen ekler. K1→K2 farkı Yürütücüye verilen dokümanların (klasik RAG), K2→K3 farkı planın kodla fiziksel denetiminin, K3→K4 farkı RAG Doğrulayıcı ajanın katkısıdır.

Başarı = simülatörde hatasız **ve** kuyuların son içeriği doğru. F1 = prosedür doğruluğu (beklenen kuyular ya da karışımlar ile üretilenlerin kesinlik ve duyarlılığından; protokol üretilmeyen koşuda 0). nRMSE = her kuyu ve reaktif için µL farklarının karekök ortalaması / beklenen hacimlerin ortalaması; yalnızca çalışan protokollerde ölçülür (n). Hatalı plan engelleme = uygulansa yanlış sonuç verecek planlardan doğrulama katmanının reddettikleri (halüsinasyon engellemenin bu projedeki karşılığı); K1 ve K2'de doğrulama kapalı olduğu için 0'dır, hatalı planların etkisi orada Başarı ve F1'den okunur. Yanlış ret = doğrulama katmanının gördüğü doğru planlardan reddettikleri (yanlış reddedilen / görülen doğru plan); doğrulamanın kapalı olduğu koşullarda plan hiç reddedilmediği için 0'dır. Bu oran, engelleme oranının yanındaki maliyettir: ikisi birlikte okunmalıdır. Süreye limit beklemeleri dahil değildir.

## Teste göre başarı

| Test | K1 | K2 | K3 | K4 |
|---|---|---|---|---|
| T1 | 2/2 (%100) | 1/2 (%50) | 2/2 (%100) | 2/2 (%100) |
| T10 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T11 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T12 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T2 | 1/2 (%50) | 1/2 (%50) | 1/2 (%50) | 0/2 (%0) |
| T3 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T4 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T5 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T6 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T7 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T8 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |
| T9 | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) | 2/2 (%100) |

## Ayrıntılar

| Koşul | Koda ulaşan | Simülatörde hatasız (koda ulaşanlarda) | Plan reddiyle biten | Yeniden plan (ort.) | Onay doğru |
|---|---|---|---|---|---|
| K1 Yalnız LLM | 24/24 (%100) | 24/24 (%100) | 0/24 (%0) | 0.0 | 24/24 (%100) |
| K2 Klasik RAG | 24/24 (%100) | 22/24 (%92) | 0/24 (%0) | 0.0 | 24/24 (%100) |
| K3 RAG + fiziksel denetim | 24/24 (%100) | 24/24 (%100) | 0/24 (%0) | 0.0 | 24/24 (%100) |
| K4 RAG + Doğrulayıcı ajan (tam sistem) | 24/24 (%100) | 23/24 (%96) | 0/24 (%0) | 0.0 | 24/24 (%100) |

Koda ulaşan = plan kabul edildi ve Yürütücü kod yazdı; plan reddiyle biten koşularda kod yoktur, bu yüzden "simülatörde hatasız" yalnızca koda ulaşanlar içinde sayılır. Onay doğru = güvenlik kuralları kritik işlemi yalnızca kritik görevlerde yakaladı (tehlikeli/pahalı reaktif, sıcaklık, uç sayısı, toplam hacim); güvenlik katmanı bütün koşullarda açıktır (insana sorulup sorulmadığı `onay_soruldu` sütunundadır).

## Bağımsız puanlama kontrolü

96/96 koşuda, puanlayıcının (safety/physical.py üzerinden) hesapladığı son kuyu içeriği, ondan bağımsız yazılmış ikinci hesapla (tests/independent.py) birebir aynı çıktı.

SINIRLILIK: iki hesap aynı fiziksel varsayımları paylaşır (sıvılar kuyuda hemen karışır, uçtaki karışım orantılı boşalır). Bu kontrol kodlama hatasını yakalar, ortak bir modelleme hatasını yakalamaz; onun için her görevden bir koşu ayrıca elle doğrulanmalıdır.

## Başarısız koşular

| Koşul | Test | Tekrar | Neden |
|---|---|---|---|
| K2 | T1 | 1 | Yürütücü 3 denemede başaramadı. Son hata: Fiziksel hata (simülatör bunu hata saymadı): plate A1: 0 µL varken 50 µL çekildi |
| K3 | T2 | 1 | plate A8: beklenen A1:99.61+A2:0.3906, bulunan A1:199.2+A2:0.7812 |
| K4 | T2 | 1 | plate A1: beklenen A1:50+A2:50, bulunan A1:25+A2:25; plate A2: beklenen A1:75+A2:25, bulunan A1:37.5+A2:12.5; plate A3: beklenen A1:87.5+A2:12.5, bulunan A1:43. |
| K1 | T2 | 2 | plate A8: beklenen A1:99.61+A2:0.3906, bulunan A1:199.2+A2:0.7812 |
| K2 | T2 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 65]: 'ProtocolContext' object has no attribute 'trash' |
| K4 | T2 | 2 | Yürütücü 3 denemede başaramadı. Son hata: RuntimeError [line 56]: If blow out is called without an explicit location, another method that moves to a location (s |
