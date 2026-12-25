"""
tests/independent.py - Kuyuların son içeriğini, safety/physical.py'den BAĞIMSIZ,
yalnızca toplama ve çıkarmayla ikinci kez hesaplar. LLM yok.

NEDEN VAR: Puanlayıcı (tests/grader.py) robot adımlarını safety/physical.py'deki
Bench ile sanal masaya uyguluyor. Aynı Bench, K3 ve K4 koşullarında planın
fiziksel denetiminde de kullanılıyor; yani sistemi yönlendiren hesap ile sistemi
puanlayan hesap aynı. Bench'te bir kodlama hatası olsaydı bu hata hem ajanı
yanıltır hem de puanlamada görünmezdi.

Bu dosya aynı sonucu bilerek başka bir yazımla üretir; cross_check() iki sonucu
karşılaştırır ve farkları döndürür. Her koşuda çalışır, sonucu results.csv'deki
"puanlama_uyusmazligi" sütununa yazılır.

SINIRLILIK (raporda da yazılmalı): iki hesap aynı fiziksel varsayımları paylaşır
(sıvılar kuyuda hemen ve tam karışır, uçtaki karışım orantılı boşalır). Bu kontrol
iki uygulamadan birindeki KODLAMA hatasını yakalar; ortak bir MODELLEME hatasını
yakalamaz. Onun için her görevden bir koşunun elle doğrulanması gerekir.

Bu dosya bilerek yalnızca lab_config'i import eder; safety/ ile hiçbir kod paylaşmaz.
"""

import lab_config as lab

AIR = "hava"
TRASH = "cop"
NOISE_UL = 0.01   # bu kadarın altındaki artıklar yok sayılır
DIFF_UL = 0.05    # iki hesap bu kadardan fazla ayrılırsa uyuşmazlık sayılır


def final_contents(operations: list[dict]) -> dict[str, dict[str, float]]:
    """Adımları uygular ve deneyin ürettiği kuyuları döndürür (reaktif gözleri hariç).

    Yazım bilerek Bench'ten farklıdır: kuyular ve uç, (reaktif -> µL) çiftlerinin
    listesi gibi değil, her adımda yeniden kurulan sözlükler olarak taşınır.
    """
    sources = {f"reservoir {well}": well for well in lab.REAGENTS}
    wells = {place: {well: float(lab.RESERVOIR_WELL_MAX_UL)} for place, well in sources.items()}
    tip: dict[str, float] = {}

    for op in operations:
        kind = op["op"]
        if kind in ("uc_al", "uc_birak"):
            tip = {}                       # uçtaki sıvı uçla birlikte gider
        elif kind == "hava":
            tip = merge(tip, {AIR: float(op["ul"])})
        elif kind == "cek":
            tip, wells = withdraw(tip, wells, op["yer"], float(op["ul"]))
        elif kind == "bosalt":
            tip, wells = deposit(tip, wells, op["yer"], float(op["ul"]))
        elif kind == "ufle":
            tip, wells = deposit(tip, wells, op["yer"], sum(tip.values()))

    return {
        place: {r: v for r, v in content.items() if v > NOISE_UL}
        for place, content in wells.items()
        if place not in sources and sum(content.values()) > NOISE_UL
    }


def merge(a: dict[str, float], b: dict[str, float]) -> dict[str, float]:
    """İki içeriği toplayarak YENİ bir sözlük döndürür (hiçbirini değiştirmez)."""
    return {key: a.get(key, 0.0) + b.get(key, 0.0) for key in set(a) | set(b)}


def scale(content: dict[str, float], factor: float) -> dict[str, float]:
    return {key: value * factor for key, value in content.items()}


def withdraw(tip, wells, place, volume):
    """Kuyudan hacim çeker: içerik oranları korunarak uca aktarılır."""
    content = wells.get(place, {})
    available = sum(content.values())
    if available <= 0:
        return tip, wells                       # boş kuyudan hiçbir şey gelmez
    taken = min(volume, available)
    share = taken / available
    moved = scale(content, share)
    wells = dict(wells)
    wells[place] = {key: content[key] - moved[key] for key in content}
    return merge(tip, moved), wells


def deposit(tip, wells, place, volume):
    """Uçtaki karışımdan hacim boşaltır: orantılı pay kuyuya eklenir, hava kaybolur."""
    in_tip = sum(tip.values())
    if in_tip <= 0:
        return tip, wells
    share = min(volume / in_tip, 1.0)
    moved = scale(tip, share)
    tip = {key: tip[key] - moved[key] for key in tip}
    moved.pop(AIR, None)                        # hava kuyuda kalmaz
    if place == TRASH or not moved:
        return tip, wells
    wells = dict(wells)
    wells[place] = merge(wells.get(place, {}), moved)
    return tip, wells


def cross_check(operations: list[dict], products: dict[str, dict[str, float]]) -> list[str]:
    """Bağımsız hesapla puanlayıcının sonucunu karşılaştırır; farkları döndürür.

    products: tests/grader.py'nin (yani Bench'in) hesapladığı son içerik.
    Boş liste = iki hesap aynı sonucu verdi.
    """
    mine = final_contents(operations)
    problems = []
    for place in sorted(set(mine) | set(products)):
        a, b = mine.get(place, {}), products.get(place, {})
        for reagent in sorted(set(a) | set(b)):
            x, y = a.get(reagent, 0.0), b.get(reagent, 0.0)
            if abs(x - y) > DIFF_UL:
                problems.append(f"{place}/{reagent}: bağımsız {x:.4g} µL, puanlayıcı {y:.4g} µL")
    return problems
