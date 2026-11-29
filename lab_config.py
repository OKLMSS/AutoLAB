"""
lab_config.py - Laboratuvarın "tek doğruluk kaynağı".

Pipet, slot, reaktif ve güvenlik eşikleri SADECE burada tanımlanır.
Diğer dosyalar (ajanlar, safety/rules.py ...) bu değerleri import eder;
böylece bir eşik değişince tek satır değiştirmek yeterli olur.

Yazım kuralı: BÜYÜK_HARFLİ isimler sabittir, program çalışırken değiştirilmez.
"""

# --------------------------------------------------------------------------
# 1) Robot
# --------------------------------------------------------------------------
ROBOT_TYPE = "OT-2"
API_LEVEL = "2.20"  # Opentrons Protocol API sürümü (metin olmalı, sayı değil)

# --------------------------------------------------------------------------
# 2) Pipet
# --------------------------------------------------------------------------
PIPETTE = {
    "name": "p300_single_gen2",
    "mount": "left",
    "min_volume_ul": 20,
    "max_volume_ul": 300,
}

# --------------------------------------------------------------------------
# 3) Masa düzeni (deck): slot numarası -> o slotta ne var
#    "role" alanı kodda okunabilirlik içindir; Opentrons'un bildiği isim "load_name".
# --------------------------------------------------------------------------
DECK = {
    1: {"role": "tiprack", "load_name": "opentrons_96_tiprack_300ul"},
    2: {"role": "plate", "load_name": "corning_96_wellplate_360ul_flat"},
    3: {"role": "reservoir", "load_name": "nest_12_reservoir_15ml"},
}

PLATE_WELL_MAX_UL = 360          # hedef plakada bir kuyunun kapasitesi
RESERVOIR_WELL_MAX_UL = 15_000   # rezervuarda bir gözün kapasitesi (15 mL)

# --------------------------------------------------------------------------
# 4) Reaktifler: slot 3'teki rezervuarın kuyusu -> içinde ne var
#    "labels" bir listedir: ileride aynı reaktif hem tehlikeli hem pahalı olabilir.
#    Etiketleri sabit yapıyoruz ki yazım hatası ("tehlkeli") sessizce geçmesin:
#    yanlış yazılan sabit adı NameError / ImportError verir.
# --------------------------------------------------------------------------
LABEL_HAZARDOUS = "tehlikeli"
LABEL_EXPENSIVE = "pahali"

REAGENTS = {
    "A1": {"name": "su", "labels": []},
    "A2": {"name": "kırmızı boya", "labels": []},
    "A3": {"name": "mavi boya", "labels": []},
    "A4": {"name": "asit", "labels": [LABEL_HAZARDOUS]},
    "A5": {"name": "enzim", "labels": [LABEL_EXPENSIVE]},
}

# --------------------------------------------------------------------------
# 5) Kritik eşikler: insan onayı gerektiren sınırlar
#    Hepsi "BÜYÜKTÜR" (>) ile karşılaştırılır: tam 48 uç onay istemez, 49 ister.
# --------------------------------------------------------------------------
MAX_TOTAL_REAGENT_UL = 5_000   # 5 mL; kodun her yerinde µL kullanıyoruz
MAX_TIPS = 48
MAX_TEMPERATURE_C = 70

# Yürütücü bu kadar denemede başaramazsa Ana ajan kullanıcıya nedenini bildirir.
MAX_FIX_ATTEMPTS = 3

# RAG Doğrulayıcı planı reddederse Ana ajan gerekçeyle bu kadar kez yeniden plan yapar.
MAX_REPLANS = 1

APPROVAL_LABELS = [LABEL_HAZARDOUS, LABEL_EXPENSIVE]  # bu etiketler insan onayı ister

# False: sıradan görevler insana sorulmadan simülatörde çalışır (bu proje).
# GERÇEK ROBOTA GEÇİLİRSE True yapılmalı: her çalıştırmadan önce insan onayı istenir.
FINAL_RUN_REQUIRES_APPROVAL = False
