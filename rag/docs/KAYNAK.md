# Kaynak

Opentrons deposu, v8.8.2 etiketi (kurulu simülatörle aynı sürüm), `api/docs/v2`.
https://github.com/Opentrons/opentrons/tree/v8.8.2/api/docs/v2
Lisans: Apache License 2.0. İndirme: 25 Kasım 2026.

Yapılan değişiklikler:
- Flex robotuna, çok kanallı pipetlere ve sıvı sınıflarına (liquid class) özgü bölümler çıkarıldı.
- reStructuredText işaretleri sadeleştirildi, `|apiLevel|` yerine 2.20 yazıldı.
- Örneklerde GEN1 `p300_single` yerine `p300_single_gen2` yazıldı, başa kısa açıklama eklendi.
- Örneklerin masa düzeni (slotlar, rezervuar) bizimkinden farklıdır; kodlayıcı kendi şablonunu kullanır.

## trash_and_tip_disposal.txt (sonradan eklendi)

Bu dosya yukarıdaki depodan olduğu gibi alınmadı; bu projede yazıldı. Eklenme tarihi:
23 Aralık 2026.

Neden eklendi: 60 koşuluk değerlendirmede başarısızlıkların bir bölümü, dil modelinin
Protocol API 2.20'de bulunmayan çöp kutusu çağrılarını kullanmasından kaynaklandı
(`protocol.trash_container`, `fixed_trash['A1']`, `TrashBin.wells()`). Doküman kümesinde
çöp kutusunu doğrudan anlatan bir bölüm yoktu.

İçeriğin kaynağı ve doğrulanması:
- Doğru kullanımlar Opentrons v8.8.2 dokümanlarındaki `pipette_tips.txt` ve `liquids.txt`
  bölümlerine dayanır (`drop_tip`, `return_tip`, `blow_out`, `InstrumentContext.trash_container`).
- Dosyadaki her örnek ve her hata mesajı, kurulu `opentrons==8.8.2` simülatöründe
  çalıştırılarak doğrulandı; hata metinleri simülatörün ürettiği metinlerdir.

Bu dosya (KAYNAK.md) indekslenmez (yalnızca .txt ve .py indekslenir).
