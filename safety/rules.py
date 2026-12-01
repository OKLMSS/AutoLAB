"""
safety/rules.py - Kritik işlemleri yakalayan kurallar.

Burada LLM YOKTUR: aynı plan her zaman aynı sonucu verir. Bütün eşikler
lab_config'ten gelir. Sınırlar ">" ile karşılaştırılır: tam eşik onay istemez.

check()              -> PLANI denetler (kod yazılmadan önce)
check_run()          -> kodun simülasyonda GERÇEKTEN yaptıklarını denetler; plan "su"
                        deyip kod asit kullanırsa bunu yakalar
critical_operations() -> hangi işlemlerin "kritik" sayılıp insan onayına gittiğinin
                        listesi (lab_config'ten üretilir, rapora aynen konabilir)

Listeyi görmek için:  python -m safety.rules
"""

import math
import re


def check(plan: list[dict], lab_config, talimat: str = "") -> list[dict]:
    """Planı (ve talimat metnini) kurallara göre denetler; ihlal listesi döndürür.

    Her ihlal: {"kural": kısa ad, "aciklama": insana gösterilecek metin, "yer": ...}
    Boş liste = sorun yok.
    """
    violations = []
    violations += check_labels(plan, lab_config)
    violations += check_total_volume(plan, lab_config)
    violations += check_tips(plan, lab_config)
    violations += check_temperature(plan, lab_config)
    violations += check_instruction_temperature(talimat, lab_config)
    return violations


def violation(rule: str, text: str, place: str | None = None) -> dict:
    """place: ihlalin bağlı olduğu yer ("reservoir A4"); yeri olmayan kurallarda None.

    Onay karşılaştırması (kural, yer) çiftiyle yapılır: insan asidi onayladıysa
    bu, aynı kuraldaki başka bir tehlikeli reaktifi onayladığı anlamına gelmez.
    """
    return {"kural": rule, "aciklama": text, "yer": place}


def check_labels(plan: list[dict], lab_config) -> list[dict]:
    """Tehlikeli / pahalı etiketli reaktif kullanılıyor mu?"""
    violations = []
    for well, reagent in lab_config.REAGENTS.items():
        labels = [x for x in reagent["labels"] if x in lab_config.APPROVAL_LABELS]
        if not labels:
            continue
        steps = [s["adim"] for s in plan if uses_reagent(s, well, reagent["name"])]
        if steps:
            for label in labels:
                violations.append(
                    violation(
                        f"{label}_reaktif",
                        f"{label} reaktif: {reagent['name']} (reservoir {well}), adım {steps}",
                        f"reservoir {well}",
                    )
                )
    return violations


def uses_reagent(step: dict, well: str, name: str) -> bool:
    """Adım bu reaktife dokunuyor mu? Kuşkuda kalırsa True döner (fazla sormak güvenli)."""
    location = f"reservoir {well}"
    if location in (step["kaynak"], step["hedef"]):
        return True
    # Kaynak plaka olabilir: "plate B1 -> plate C1 (seyreltilmiş asit)"
    return plain(name) in plain(str(step["reaktif"]))


def plain(text: str) -> str:
    """Büyük/küçük harf farkını kaldırır. "ASİT".lower() Python'da "asit" VERMEZ."""
    return text.replace("İ", "i").replace("I", "i").replace("ı", "i").lower()


def check_total_volume(plan: list[dict], lab_config) -> list[dict]:
    """Rezervuardan çekilen toplam. Karıştırma ve kuyular arası aktarım sayılmaz."""
    total = sum(
        step["hacim_ul"]
        for step in plan
        if step["kaynak"].startswith("reservoir") and step["islem"] != "karistir"
    )
    limit = lab_config.MAX_TOTAL_REAGENT_UL
    if total > limit:
        return [violation("toplam_hacim", f"toplam reaktif {total:g} µL (sınır {limit} µL)")]
    return []


def check_tips(plan: list[dict], lab_config) -> list[dict]:
    """Uç sayısı TAHMİNİ: her adım, pipet kapasitesine göre kaç parçaysa o kadar uç.

    Gerçek sayı koda bağlıdır; burada bilerek yüksek tahmin ediyoruz.
    """
    capacity = lab_config.PIPETTE["max_volume_ul"]
    tips = sum(math.ceil(step["hacim_ul"] / capacity) for step in plan)
    limit = lab_config.MAX_TIPS
    if tips > limit:
        return [violation("uc_sayisi", f"tahmini uç sayısı {tips} (sınır {limit})")]
    return []


def check_temperature(plan: list[dict], lab_config) -> list[dict]:
    """sicaklik_c isteğe bağlı bir alandır; yoksa adım atlanır."""
    limit = lab_config.MAX_TEMPERATURE_C
    return [
        violation("sicaklik", f"adım {s['adim']}: {s['sicaklik_c']} °C (sınır {limit} °C)")
        for s in plan
        if s.get("sicaklik_c") is not None and s["sicaklik_c"] > limit
    ]


# "90 °C", "90°C", "90°", "90 ℃", "90 derece", "90 santigrat". Düz "C" bilerek yok: "5 C1" kuyu adıdır.
TEMPERATURE_PATTERN = re.compile(
    r"(-?\d+(?:[.,]\d+)?)\s*(?:°\s*C?|℃|derece|santigrat)", re.IGNORECASE
)


def check_instruction_temperature(talimat: str, lab_config) -> list[dict]:
    """Talimat metnindeki sıcaklıklar. Planlayıcı (LLM) sicaklik_c alanını yazmayı
    unutsa bile kullanıcının yazdığı sıcaklık gözden kaçmasın."""
    limit = lab_config.MAX_TEMPERATURE_C
    violations = []
    for match in TEMPERATURE_PATTERN.finditer(talimat):
        value = float(match.group(1).replace(",", "."))
        if value > limit:
            violations.append(
                violation("sicaklik", f"talimatta {value:g} °C geçiyor (sınır {limit} °C)")
            )
    return violations


def check_run(operations: list[dict] | None, lab_config) -> list[dict]:
    """Simülasyonda gerçekten yapılan işlemleri denetler."""
    if operations is None:
        return [violation("okunamadi", "kod: robot adımları okunamadı, denetlenemedi")]

    violations = []
    touched = {op["yer"] for op in operations if "yer" in op}
    for well, reagent in lab_config.REAGENTS.items():
        for label in reagent["labels"]:
            if label in lab_config.APPROVAL_LABELS and f"reservoir {well}" in touched:
                violations.append(
                    violation(
                        f"{label}_reaktif",
                        f"kod: {label} reaktif kullanıyor: {reagent['name']} (reservoir {well})",
                        f"reservoir {well}",
                    )
                )

    total = sum(
        op["ul"]
        for op in operations
        if op["op"] == "cek" and op["yer"].startswith("reservoir") and not op["karistirma"]
    )
    if total > lab_config.MAX_TOTAL_REAGENT_UL:
        violations.append(
            violation(
                "toplam_hacim",
                f"kod: toplam reaktif {total:g} µL (sınır {lab_config.MAX_TOTAL_REAGENT_UL} µL)",
            )
        )

    tips = sum(op["op"] == "uc_al" for op in operations)
    if tips > lab_config.MAX_TIPS:
        violations.append(
            violation("uc_sayisi", f"kod: {tips} uç kullanıyor (sınır {lab_config.MAX_TIPS})")
        )
    return violations


# --------------------------------------------------------------------------
# Kritik işlemler listesi: insan onayına ne gider, ne gitmez?
# --------------------------------------------------------------------------
def critical_operations(lab_config) -> list[tuple[str, str, str]]:
    """(işlem, ne zaman denetlenir, ne olur) satırları. Eşikler lab_config'ten okunur;
    bir eşik değişince liste de kendiliğinden değişir."""
    def reagents(label: str) -> str:
        found = [f"{r['name']} (reservoir {w})" for w, r in lab_config.REAGENTS.items()
                 if label in r["labels"]]
        return ", ".join(found) or "şu an yok"

    rows = []
    for label in lab_config.APPROVAL_LABELS:
        rows.append((f'"{label}" etiketli reaktif kullanımı: {reagents(label)}',
                     "plan + çalışan kod", "insan onayı"))
    rows += [
        (f"Rezervuardan çekilen toplam > {lab_config.MAX_TOTAL_REAGENT_UL} µL",
         "plan + çalışan kod", "insan onayı"),
        (f"Uç sayısı > {lab_config.MAX_TIPS} (planda tahmin, kodda gerçek sayı)",
         "plan + çalışan kod", "insan onayı"),
        (f"Sıcaklık > {lab_config.MAX_TEMPERATURE_C} °C (planda sicaklik_c ya da talimat metninde)",
         "plan + talimat", "insan onayı"),
        ("Kodun, planda onaylanmamış kritik bir işlem yapması (ör. plan su, kod asit)",
         "çalışan kod", "ikinci insan onayı"),
        ("Her nihai çalıştırma (FINAL_RUN_REQUIRES_APPROVAL = "
         f"{lab_config.FINAL_RUN_REQUIRES_APPROVAL}; gerçek robotta True yapılmalı)",
         "çalışan kod", "insan onayı" if lab_config.FINAL_RUN_REQUIRES_APPROVAL else "şu an kapalı"),
        ("Dosya, ağ, işletim sistemi erişimi (import os, open, eval ...)",
         "kod çalıştırılmadan önce", "sorulmaz, doğrudan reddedilir"),
        ("Kuyu taşması, boş kuyudan çekme, pipet alt sınırının altı, kaynağın kirlenmesi",
         "plan + çalışan kod", "sorulmaz, hata sayılır ve düzeltilir"),
        ("Sıradan aktarma, karıştırma, atma (yukarıdakilerden biri değilse)",
         "-", "sorulmaz, doğrudan çalışır"),
    ]
    return rows


if __name__ == "__main__":
    import sys

    import lab_config

    sys.stdout.reconfigure(encoding="utf-8")
    print("| İşlem | Ne zaman denetlenir | Sonuç |\n|---|---|---|")
    for operation, when, result in critical_operations(lab_config):
        print(f"| {operation} | {when} | {result} |")
