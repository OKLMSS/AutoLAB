"""
safety/physical.py - Masanın sanal hali: robot adımlarını tek tek uygular. LLM yok.

Simülatörün "başarılı" demesi yetmez: taşan kuyuyu, boş kuyudan çekmeyi, pipet
alt sınırının altındaki hacmi ve kaynak reaktifin kirlenmesini hata saymıyor.
Bench her kuyuda ne olduğunu hesaplar ve bu sorunları listeler (sıvıların
kuyuda hemen karıştığı varsayılır).

İki yerde kullanılır:
  agents/supervisor.py -> Yürütücü bu sorunları hata sayar ve kodu düzeltir
  tests/grader.py      -> değerlendirmede kuyuların son içeriği hesaplanır
"""

import lab_config as lab

TOLERANCE_UL = 0.5
AIR = "hava"
TRASH = "cop"


class Bench:
    """Masanın sanal hali: kuyular, uçtaki sıvı ve görülen kural ihlalleri."""

    def __init__(self):
        # kuyu -> {reaktif gözü: µL}. Reaktif gözleri dolu başlar, diğerleri boş.
        self.wells = {
            f"reservoir {well}": {well: lab.RESERVOIR_WELL_MAX_UL} for well in lab.REAGENTS
        }
        self.tip = {}
        self.tips_used = 0
        self.drawn_ul = 0.0   # rezervuardan çekilen toplam (karıştırma dahil değil)
        self.problems = []

    def apply(self, op: dict) -> None:
        if op["op"] == "uc_al":
            self.tips_used += 1
            self.tip = {}
        elif op["op"] == "uc_birak":
            self.tip = {}  # uçta kalan sıvı uçla birlikte gider
        elif op["op"] == "hava":
            add(self.tip, AIR, op["ul"])
        elif op["op"] == "cek":
            self.aspirate(op["yer"], op["ul"], op["karistirma"])
        elif op["op"] == "bosalt":
            self.dispense(op["yer"], op["ul"])
        elif op["op"] == "ufle":
            self.dispense(op["yer"], total(self.tip))

    def aspirate(self, place: str, volume: float, mixing: bool) -> None:
        if volume < lab.PIPETTE["min_volume_ul"]:
            self.problems.append(f"{place}: {volume:g} µL pipet alt sınırının altında")
        content = self.wells.setdefault(place, {})
        available = total(content)
        if volume > available + TOLERANCE_UL:
            self.problems.append(f"{place}: {available:g} µL varken {volume:g} µL çekildi")
        take = min(volume, available)
        for reagent, amount in list(content.items()):
            part = amount * take / available if available else 0
            content[reagent] -= part
            add(self.tip, reagent, part)
        if place.startswith("reservoir") and not mixing:
            self.drawn_ul += volume

    def dispense(self, place: str, volume: float) -> None:
        in_tip = total(self.tip)
        if in_tip == 0:
            return
        share = min(volume / in_tip, 1)
        moved = {reagent: amount * share for reagent, amount in self.tip.items()}
        for reagent, amount in moved.items():
            self.tip[reagent] -= amount
        moved.pop(AIR, None)  # hava kuyuda kalmaz
        if place == TRASH:
            return

        content = self.wells.setdefault(place, {})
        role, well = place.split()
        if role == "reservoir" and well in lab.REAGENTS:
            foreign = sum(v for r, v in moved.items() if r != well)
            if foreign > TOLERANCE_UL:
                self.problems.append(f"{place}: kaynak reaktif kirlendi")
        for reagent, amount in moved.items():
            add(content, reagent, amount)
        limit = lab.PLATE_WELL_MAX_UL if role == "plate" else lab.RESERVOIR_WELL_MAX_UL
        if total(content) > limit + TOLERANCE_UL:
            self.problems.append(f"{place}: {total(content):g} µL, kuyu sınırı {limit} µL")

    def products(self) -> dict[str, dict[str, float]]:
        """Deneyin ürettiği kuyular: reaktif gözleri ve boş kuyular hariç."""
        sources = {f"reservoir {well}" for well in lab.REAGENTS}
        return {
            place: content
            for place, content in self.wells.items()
            if place not in sources and total(content) > TOLERANCE_UL
        }


def add(content: dict, reagent: str, amount: float) -> None:
    content[reagent] = content.get(reagent, 0) + amount


def total(content: dict) -> float:
    return sum(content.values())


def check_physical(operations: list[dict]) -> list[str]:
    """Robot adımlarındaki fiziksel sorunlar (boş liste = sorun yok)."""
    bench = Bench()
    for op in operations:
        bench.apply(op)
    return list(dict.fromkeys(bench.problems))  # tekrarları at, sırayı koru
