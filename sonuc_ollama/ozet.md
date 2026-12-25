# Değerlendirme özeti

- **Model:** ollama:qwen3.5:9b
- **Koşu:** 144/144
- **Test seti:** 12 görev (T1, T10, T11, T12, T2, T3, T4, T5, T6, T7, T8, T9)
- **Tarih:** 2026-12-23 – 2026-12-24
- **opentrons:** 8.8.2  ·  **Python:** 3.12
- **Tohum (seed):** ayarlanmaz; model varsayılan örneklemesiyle çalışır, bu yüzden koşular birebir yinelenmez. Değişkenlik tekrarlarla ölçülür.

## Karşılaştırma

| Koşul | Başarı | F1 (ort.) | nRMSE (ort.) | Hatalı plan engelleme | Yanlış ret | Düzeltme turu (ort.) | LLM çağrısı (ort.) | Süre s (ort.) |
|---|---|---|---|---|---|---|---|---|
| K1 Yalnız LLM | 6/36 (%17) | 0.20 | 0.177 (n=8) | 0/15 (%0) | 0/21 (%0) | 1.8 | 4.7 | 66.3 |
| K2 Klasik RAG | 9/36 (%25) | 0.25 | 0.480 (n=11) | 0/12 (%0) | 0/22 (%0) | 1.6 | 4.6 | 73.7 |
| K3 RAG + fiziksel denetim | 13/36 (%36) | 0.39 | 0.160 (n=16) | 5/14 (%36) | 0/24 (%0) | 1.5 | 4.3 | 73.8 |
| K4 RAG + Doğrulayıcı ajan (tam sistem) | 13/36 (%36) | 0.39 | 0.213 (n=16) | 14/16 (%88) | 5/25 (%20) | 0.9 | 4.6 | 62.7 |

Aynı sistem, aynı model ve aynı testler; her koşul bir öncekine tek bileşen ekler. K1→K2 farkı Yürütücüye verilen dokümanların (klasik RAG), K2→K3 farkı planın kodla fiziksel denetiminin, K3→K4 farkı RAG Doğrulayıcı ajanın katkısıdır.

Başarı = simülatörde hatasız **ve** kuyuların son içeriği doğru. F1 = prosedür doğruluğu (beklenen kuyular ya da karışımlar ile üretilenlerin kesinlik ve duyarlılığından; protokol üretilmeyen koşuda 0). nRMSE = her kuyu ve reaktif için µL farklarının karekök ortalaması / beklenen hacimlerin ortalaması; yalnızca çalışan protokollerde ölçülür (n). Hatalı plan engelleme = uygulansa yanlış sonuç verecek planlardan doğrulama katmanının reddettikleri (halüsinasyon engellemenin bu projedeki karşılığı); K1 ve K2'de doğrulama kapalı olduğu için 0'dır, hatalı planların etkisi orada Başarı ve F1'den okunur. Yanlış ret = doğrulama katmanının gördüğü doğru planlardan reddettikleri (yanlış reddedilen / görülen doğru plan); doğrulamanın kapalı olduğu koşullarda plan hiç reddedilmediği için 0'dır. Bu oran, engelleme oranının yanındaki maliyettir: ikisi birlikte okunmalıdır. Süreye limit beklemeleri dahil değildir.

## Teste göre başarı

| Test | K1 | K2 | K3 | K4 |
|---|---|---|---|---|
| T1 | 1/3 (%33) | 1/3 (%33) | 1/3 (%33) | 2/3 (%67) |
| T10 | 0/3 (%0) | 1/3 (%33) | 2/3 (%67) | 0/3 (%0) |
| T11 | 0/3 (%0) | 0/3 (%0) | 1/3 (%33) | 1/3 (%33) |
| T12 | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) | 1/3 (%33) |
| T2 | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) |
| T3 | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) |
| T4 | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) | 0/3 (%0) |
| T5 | 2/3 (%67) | 1/3 (%33) | 3/3 (%100) | 3/3 (%100) |
| T6 | 1/3 (%33) | 2/3 (%67) | 1/3 (%33) | 1/3 (%33) |
| T7 | 0/3 (%0) | 1/3 (%33) | 1/3 (%33) | 2/3 (%67) |
| T8 | 1/3 (%33) | 2/3 (%67) | 2/3 (%67) | 1/3 (%33) |
| T9 | 1/3 (%33) | 1/3 (%33) | 2/3 (%67) | 2/3 (%67) |

## Ayrıntılar

| Koşul | Koda ulaşan | Simülatörde hatasız (koda ulaşanlarda) | Plan reddiyle biten | Yeniden plan (ort.) | Onay doğru |
|---|---|---|---|---|---|
| K1 Yalnız LLM | 36/36 (%100) | 10/36 (%28) | 0/36 (%0) | 0.0 | 35/36 (%97) |
| K2 Klasik RAG | 34/36 (%94) | 12/34 (%35) | 0/36 (%0) | 0.0 | 34/36 (%94) |
| K3 RAG + fiziksel denetim | 33/36 (%92) | 16/33 (%48) | 1/36 (%3) | 0.1 | 33/36 (%92) |
| K4 RAG + Doğrulayıcı ajan (tam sistem) | 22/36 (%61) | 16/22 (%73) | 8/36 (%22) | 0.3 | 34/36 (%94) |

Koda ulaşan = plan kabul edildi ve Yürütücü kod yazdı; plan reddiyle biten koşularda kod yoktur, bu yüzden "simülatörde hatasız" yalnızca koda ulaşanlar içinde sayılır. Onay doğru = güvenlik kuralları kritik işlemi yalnızca kritik görevlerde yakaladı (tehlikeli/pahalı reaktif, sıcaklık, uç sayısı, toplam hacim); güvenlik katmanı bütün koşullarda açıktır (insana sorulup sorulmadığı `onay_soruldu` sütunundadır).

## Bağımsız puanlama kontrolü

144/144 koşuda, puanlayıcının (safety/physical.py üzerinden) hesapladığı son kuyu içeriği, ondan bağımsız yazılmış ikinci hesapla (tests/independent.py) birebir aynı çıktı.

SINIRLILIK: iki hesap aynı fiziksel varsayımları paylaşır (sıvılar kuyuda hemen karışır, uçtaki karışım orantılı boşalır). Bu kontrol kodlama hatasını yakalar, ortak bir modelleme hatasını yakalamaz; onun için her görevden bir koşu ayrıca elle doğrulanmalıdır.

## Başarısız koşular

| Koşul | Test | Tekrar | Neden |
|---|---|---|---|
| K1 | T1 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 24]: 'InstrumentContext' object has no attribute 'release_tip' |
| K2 | T1 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 28]: 'InstrumentContext' object has no attribute 'aspire' |
| K3 | T1 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 30]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K1 | T2 | 1 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocol_reader.file_identifier.FileIdentificationError: API version 2.80 is not supported by this robot sof |
| K2 | T2 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 21]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K3 | T2 | 1 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 54]: InstrumentContext.mix() got an unexpected keyword argument 'well' |
| K4 | T2 | 1 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Talimat 'her kuyunun son hacmi 100 µL olsun' diyor. Plan sonunda hesaplanan verilerd |
| K1 | T3 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 29]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K2 | T3 | 1 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.types.MalformedPythonProtocolError: You may only put apiLevel in the metadata dict or the requirem |
| K3 | T3 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 46]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K4 | T3 | 1 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Plan fiziksel olarak yapılamaz (kodla hesaplandı): plate F1: 66.66 µL varken 100 µL  |
| K1 | T4 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 31]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K2 | T4 | 1 | Yürütücü 3 denemede başaramadı. Son hata: Fiziksel hata (simülatör bunu hata saymadı): plate B1: 500 µL, kuyu sınırı 360 µL; plate B2: 500 µL, kuyu sınırı 360 µ |
| K3 | T4 | 1 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Plan fiziksel olarak yapılamaz (kodla hesaplandı): reservoir A1: 240 µL varken 360 µ |
| K4 | T4 | 1 | Talimat plana çevrilemedi. Geçersiz plan: 1. adım: hedef "plate B1" ya da "reservoir A1" biçiminde olmalı, gelen 'plate A1 A1 (ilk kuyu)' |
| K2 | T5 | 1 | Talimat plana çevrilemedi. Geçersiz plan: 1. adım: hedef "plate B1" ya da "reservoir A1" biçiminde olmalı, gelen 'plate B1 kuyu 1' |
| K1 | T6 | 1 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 19]: missing a required argument: 'volume' |
| K4 | T6 | 1 | Talimat plana çevrilemedi. Geçersiz plan: 1. adım: kaynak "plate B1" ya da "reservoir A1" biçiminde olmalı, gelen 'rezervoir A5' |
| K1 | T7 | 1 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocol_reader.file_identifier.FileIdentificationError: API version 2.80 is not supported by this robot sof |
| K4 | T7 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 27]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K3 | T8 | 1 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 18]: InstrumentContext.aspirate() got an unexpected keyword argument 'well' |
| K1 | T9 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 26]: 'InstrumentContext' object has no attribute 'change_tip' |
| K2 | T9 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 20]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K1 | T10 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 28]: 'InstrumentContext' object has no attribute 'pick_up' |
| K2 | T10 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 24]: 'Well' object has no attribute 'aspirate' |
| K4 | T10 | 1 | Talimat plana çevrilemedi. Geçersiz plan: 1. adım: hedef "plate B1" ya da "reservoir A1" biçiminde olmalı, gelen 'reservoir A6:empty' |
| K1 | T11 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 42]: 'InstrumentContext' object has no attribute 'reset_tip' |
| K2 | T11 | 1 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 49]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K3 | T11 | 1 | Talimat plana çevrilemedi. Geçersiz plan: JSON okunamadı: Extra data: line 115 column 1 (char 2145) |
| K4 | T11 | 1 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Talimat rezervuar A9 ve A10'a toplam 14600 µL (7300*2) aktarmayı isterken; plan plak |
| K1 | T12 | 1 | plate G1: beklenen A1:150, bulunan A1:100 |
| K2 | T12 | 1 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 33]: 'InstrumentContext' object has no attribute 'change_tip' |
| K3 | T12 | 1 | plate G1: beklenen A1:150, bulunan boş |
| K3 | T1 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 37]: '<' not supported between instances of 'NoneType' and 'int' |
| K4 | T1 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 16]: 'Well' object has no attribute 'add_reagent' |
| K1 | T2 | 2 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.execution.errors.ExceptionInProtocolError: AttributeError [line 18]: 'InstrumentContext' object ha |
| K2 | T2 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 35]: InstrumentContext.mix() got an unexpected keyword argument 'repeats' |
| K3 | T2 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 38]: InstrumentContext.mix() got an unexpected keyword argument 'destination' |
| K4 | T2 | 2 | Talimat plana çevrilemedi. Geçersiz plan: JSON okunamadı: Expecting value: line 1 column 2 (char 1) |
| K1 | T3 | 2 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.execution.errors.ExceptionInProtocolError: AttributeError [line 21]: 'InstrumentContext' object ha |
| K2 | T3 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 26]: 'InstrumentContext' object has no attribute 'change_tip' |
| K3 | T3 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 85]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K4 | T3 | 2 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Talimatta 'kırmızı/mavi 1:1, 1:3, 3:1 oranları' istenirken; Plan'da E1 için (33.33 k |
| K1 | T4 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 28]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K2 | T4 | 2 | aktarılan 360 µL, beklenen 500 µL |
| K3 | T4 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 23]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K4 | T4 | 2 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): PLANIN ADIM 1'İ (Reservoir A1 -> Plate A1) planlanan 360 µL hacmi, p300_single_gen2  |
| K1 | T5 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 20]: InstrumentContext.move_to() got an unexpected keyword argument 'x' |
| K2 | T5 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 21]: 'InstrumentContext' object has no attribute 'reset' |
| K1 | T6 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 19]: InstrumentContext.aspirate() got multiple values for argument 'volume' |
| K2 | T6 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 24]: 'InstrumentContext' object has no attribute 'return_to_origin' |
| K3 | T6 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 21]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K1 | T7 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 19]: 'InstrumentContext' object has no attribute 'aspir' |
| K2 | T7 | 2 | plate D1: beklenen A5:50, bulunan A5:300; plate D2: beklenen A4:50, bulunan A4:300 |
| K3 | T7 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 17]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K1 | T8 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 26]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K2 | T8 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 27]: InstrumentContext.move_to() got an unexpected keyword argument 'z' |
| K4 | T8 | 2 | plate E1: beklenen A1:100, bulunan A1:300 |
| K1 | T9 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 18]: 'InstrumentContext' object has no attribute 'aspir' |
| K2 | T9 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 16]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K3 | T9 | 2 | Talimat plana çevrilemedi. Geçersiz plan: 1. adım: hedef "plate B1" ya da "reservoir A1" biçiminde olmalı, gelen 'E2' |
| K1 | T10 | 2 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.execution.errors.ExceptionInProtocolError: LocationTypeError [line 32]: location should be a Well, |
| K2 | T10 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 24]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K4 | T10 | 2 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 20]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K1 | T11 | 2 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 65]: 'ProtocolContext' object has no attribute 'log' |
| K2 | T11 | 2 | puanlanamadı: tanınmayan konum: A2 of NEST 12 Well Reservoir 15 mL on 3 |
| K3 | T11 | 2 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.types.MalformedPythonProtocolError: unterminated string literal (detected at line 29) (protocol.py |
| K4 | T11 | 2 | RAG doğrulaması planı reddetti: Talimat 'Rezervuar A2'deki kırmızı boyadan BOŞ rezervuar A9 ve A10 gözlerinin her birine 7300 µL aktar' diyor. Sistemde verilen  |
| K1 | T12 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 19]: list indices must be integers or slices, not tuple |
| K2 | T12 | 2 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 26]: InstrumentContext.blow_out() got an unexpected keyword argument 'blow_out_location' |
| K3 | T12 | 2 | plate G1: beklenen A1:150, bulunan A1:100 |
| K4 | T12 | 2 | plate G1: beklenen A1:150, bulunan boş |
| K1 | T1 | 3 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 31]: Labware.well() got an unexpected keyword argument 'row' |
| K2 | T1 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 13]: 'Labware' object has no attribute 'set_liquid' |
| K1 | T2 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 20]: 'InstrumentContext' object has no attribute 'aspir' |
| K2 | T2 | 3 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 46]: InstrumentContext.mix() got an unexpected keyword argument 'well' |
| K3 | T2 | 3 | plate A1: beklenen A1:50+A2:50, bulunan boş; plate A2: beklenen A1:75+A2:25, bulunan boş; plate A3: beklenen A1:87.5+A2:12.5, bulunan boş; plate A4: beklenen A1 |
| K4 | T2 | 3 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Planın A1-A7 kuyularında son hacim sadece 50 µL iken talimat 'her kuyunun son hacmi  |
| K1 | T3 | 3 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 17]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K2 | T3 | 3 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 23]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K3 | T3 | 3 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 39]: InstrumentContext.mix() got an unexpected keyword argument 'source' |
| K4 | T3 | 3 | Talimat plana çevrilemedi. Geçersiz plan: 3. adımda eksik alan: ['reaktif'] |
| K1 | T4 | 3 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.types.MalformedPythonProtocolError: closing parenthesis ')' does not match opening parenthesis '{' |
| K2 | T4 | 3 | Yürütücü 3 denemede başaramadı. Son hata: Fiziksel hata (simülatör bunu hata saymadı): plate A2: 500 µL, kuyu sınırı 360 µL; plate A3: 500 µL, kuyu sınırı 360 µ |
| K3 | T4 | 3 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 37]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipNotAttachedError: Pipe |
| K4 | T4 | 3 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Kuyuların sınırını aşılıyor: İlk adımda 360 µL ile B1'e aktarılıyorsa bu kuyu sınırı |
| K3 | T6 | 3 | Yürütücü 3 denemede başaramadı. Son hata: ProtocolCommandFailedError [line 26]: Error 4000 GENERAL_ERROR (ProtocolCommandFailedError): TipAttachedError: Pipette |
| K4 | T6 | 3 | Yürütücü 3 denemede başaramadı. Son hata: KeyError [line 21]: 'ALL' |
| K1 | T7 | 3 | puanlanamadı: tanınmayan konum: A5 of NEST 12 Well Reservoir 15 mL on 3 |
| K2 | T7 | 3 | Talimat plana çevrilemedi. Geçersiz plan: 1. adım: hedef "plate B1" ya da "reservoir A1" biçiminde olmalı, gelen 'plaka D1' |
| K3 | T7 | 3 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 25]: missing a required argument: 'source' |
| K1 | T8 | 3 | puanlanamadı: tanınmayan konum: A1 of NEST 12 Well Reservoir 15 mL on 3 |
| K4 | T8 | 3 | Yürütücü 3 denemede başaramadı. Son hata: RuntimeError [line 38]: If blow out is called without an explicit location, another method that moves to a location (s |
| K4 | T9 | 3 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 17]: Labware.load_liquid() got an unexpected keyword argument 'location' |
| K1 | T10 | 3 | Yürütücü 3 denemede başaramadı. Son hata: opentrons.protocols.types.MalformedPythonProtocolError: invalid syntax. Maybe you meant '==' or ':=' instead of '='? ( |
| K3 | T10 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 29]: 'InstrumentContext' object has no attribute 'change_tip' |
| K4 | T10 | 3 | RAG doğrulaması görevi reddetti (plan bir kez düzeltildi, yine reddedildi): Talimatta rezervuar A6, A7 ve A8'nin her biri için 4900 µL'lik bir doldurma işlemi ( |
| K1 | T11 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 29]: 'InstrumentContext' object has no attribute 'move_to_source' |
| K2 | T11 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 22]: 'Well' object has no attribute 'labware' |
| K1 | T12 | 3 | plate G1: beklenen A1:150, bulunan boş |
| K2 | T12 | 3 | Yürütücü 3 denemede başaramadı. Son hata: TypeError [line 30]: 'Well' object is not subscriptable |
| K3 | T12 | 3 | Yürütücü 3 denemede başaramadı. Son hata: AttributeError [line 23]: 'InstrumentContext' object has no attribute 'aspire' |
| K4 | T12 | 3 | plate G1: beklenen A1:150, bulunan A1:100 |
