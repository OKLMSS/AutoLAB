"""
tests/log_tally.py - Puanlamanın ÜÇÜNCÜ ve en bağımsız kontrolü: simülatörün
ürettiği günlüğün ham metnini okuyup kuyuların son içeriğini elle sayar.

NEDEN VAR: puanlayıcı (tests/grader.py) kuyu içeriklerini safety/physical.py'deki
Bench ile hesaplıyor; tests/independent.py aynı hesabı başka bir yazımla yapıyor.
Ama ikisi de aynı fiziksel varsayımları paylaşıyor, yani ortak bir modelleme
hatasını ikisi de kaçırırdı. Bu dosya o boşluğu kapatır: hiçbir model kullanmaz,
yalnızca günlükteki

    Aspirating 50.0 uL from A4 of NEST 12 Well Reservoir 15 mL on slot 3 ...
    Dispensing 50.0 uL into B1 of Corning 96 Well Plate 360 µL Flat on slot 2 ...

satırlarını ayrıştırıp toplama ve çıkarma yapar. Bir insanın günlüğü okuyup
kâğıt üzerinde yapacağı sayımın aynısıdır; karışmış kuyudan çekişte oran elle
uygulanır.

KULLANIM:
    python -m tests.log_tally               # results/ klasörü
    python -m tests.log_tally sonuc_ollama  # başka bir ölçüm klasörü

Her görevden başarılı bir koşu seçer, elle sayımı beklenen sonuçla karşılaştırır
ve tabloyu basar. Çıkış kodu, bir uyuşmazlık varsa 1'dir.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
RESERVOIR_LABWARE = "NEST 12 Well Reservoir"
PLATE_LABWARE = "Corning 96 Well Plate"
REAGENT_WELLS = {"A1", "A2", "A3", "A4", "A5"}
TOLERANCE_UL = 1.0

ASPIRATE = re.compile(r"Aspirating ([\d.]+) uL from (\w+) of (.+?) on slot")
DISPENSE = re.compile(r"Dispensing ([\d.]+) uL into (\w+) of (.+?) on slot")
BLOW_OUT = re.compile(r"Blowing out at (\w+) of (.+?) on slot")


def place_of(well: str, labware: str) -> str:
    if RESERVOIR_LABWARE in labware:
        return f"reservoir {well}"
    if PLATE_LABWARE in labware:
        return f"plate {well}"
    return "cop"


def move(source: dict, target: dict, volume: float) -> None:
    """Kaynaktaki karışımdan hacim kadarını oranları koruyarak hedefe taşır."""
    available = sum(source.values())
    if available <= 0:
        return
    share = min(volume, available) / available
    for reagent, amount in list(source.items()):
        moved = amount * share
        source[reagent] = amount - moved
        target[reagent] = target.get(reagent, 0.0) + moved


def tally(log: list[str]) -> dict[str, dict[str, float]]:
    """Günlüğü okuyup deneyin ürettiği kuyuları döndürür (reaktif gözleri hariç)."""
    wells: dict[str, dict[str, float]] = {}
    tip: dict[str, float] = {}

    for line in log:
        found = ASPIRATE.search(line)
        if found:
            volume, well, labware = float(found.group(1)), found.group(2), found.group(3)
            spot = place_of(well, labware)
            if spot in wells:
                move(wells[spot], tip, volume)          # dolmuş kuyudan orantılı çekiş
            elif RESERVOIR_LABWARE in labware and well in REAGENT_WELLS:
                tip[well] = tip.get(well, 0.0) + volume  # reaktif gözü: saf reaktif
            continue

        found = DISPENSE.search(line)
        if found:
            volume, well, labware = float(found.group(1)), found.group(2), found.group(3)
            spot = place_of(well, labware)
            if spot != "cop":
                move(tip, wells.setdefault(spot, {}), volume)
            else:
                tip.clear()
            continue

        found = BLOW_OUT.search(line)
        if found:
            spot = place_of(found.group(1), found.group(2))
            if spot != "cop":
                move(tip, wells.setdefault(spot, {}), sum(tip.values()))
            else:
                tip.clear()
            continue

        if line.startswith(("Dropping", "Picking")):
            tip = {}                                     # uçtaki sıvı uçla birlikte gider

    return {
        spot: {r: round(v, 2) for r, v in content.items() if v > 0.01}
        for spot, content in wells.items()
        if spot not in {f"reservoir {w}" for w in REAGENT_WELLS}
        and sum(content.values()) > 0.01
    }


def compare(counted: dict, expected: dict) -> tuple[bool, str]:
    kind = expected["tur"]
    if kind == "toplam":
        total = sum(sum(c.values()) for c in counted.values())
        ok = abs(total - expected["toplam_ul"]) < TOLERANCE_UL
        return ok, f"toplam {total:g} µL (beklenen {expected['toplam_ul']})"

    if kind == "karisimlar":
        wanted = [{k: float(v) for k, v in m.items()} for m in expected["karisimlar"]]
        found, matched = list(counted.values()), []
        for want in wanted:
            hit = next((f for f in found if id(f) not in matched and set(f) == set(want)
                        and all(abs(f[k] - want[k]) < TOLERANCE_UL for k in want)), None)
            if hit is None:
                return False, f"aranan {len(wanted)} orandan biri eşleşmedi"
            matched.append(id(hit))
        return True, f"aranan {len(wanted)} oranın hepsi eşleşti"

    wanted = expected["kuyular"]
    if set(counted) != set(wanted):
        return False, f"kuyu kümesi farklı: {sorted(counted)} yerine {sorted(wanted)} bekleniyordu"
    for spot, content in wanted.items():
        for reagent, amount in content.items():
            got = counted[spot].get(reagent, 0.0)
            if abs(got - float(amount)) > TOLERANCE_UL:
                return False, f"{spot}/{reagent}: elle {got:g} µL, beklenen {float(amount):g} µL"
    return True, f"{len(wanted)} kuyunun hepsi ±{TOLERANCE_UL:g} µL içinde"


def main() -> int:
    folder = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "results")
    experiments = {e["id"]: e for e in
                   json.loads((ROOT / "tests" / "experiments.json").read_text(encoding="utf-8"))}

    chosen: dict[str, dict] = {}
    for path in sorted((folder / "eval_raw").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("basari") and record["test"] not in chosen:
            chosen[record["test"]] = {"yol": path, "kayit": record}
    if not chosen:
        print(f"{folder}/eval_raw içinde başarılı koşu bulunamadı.")
        return 1

    print(f"{'Görev':6} {'Koşu':24} {'Satır':>6}  {'Sonuç':8} Not")
    everything_matched = True
    for test in sorted(chosen, key=lambda t: int(t[1:])):
        record = chosen[test]["kayit"]
        counted = tally(record["log"])
        ok, note = compare(counted, experiments[test]["beklenen"])
        everything_matched &= ok
        print(f"{test:6} {chosen[test]['yol'].stem:24} {len(record['log']):>6}  "
              f"{'TUTTU' if ok else 'TUTMADI':8} {note}")

    print("\nHepsi tuttu: elle sayım puanlayıcıyla aynı sonucu verdi."
          if everything_matched else "\nUYUŞMAZLIK VAR: yukarıdaki satırlara bak.")
    return 0 if everything_matched else 1


if __name__ == "__main__":
    sys.exit(main())
