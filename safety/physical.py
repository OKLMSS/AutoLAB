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
        self.problems = []

    def apply(self, op: dict) -> None:
        if op["op"] == "uc_al":
            self.tip = {}
        elif op["op"] == "uc_birak":
            self.tip = {}  # uçta kalan sıvı uçla birlikte gider
        elif op["op"] == "hava":
            add(self.tip, AIR, op["ul"])
        elif op["op"] == "cek":
            self.aspirate(op["yer"], op["ul"])
        elif op["op"] == "bosalt":
            self.dispense(op["yer"], op["ul"])
        elif op["op"] == "ufle":
            self.dispense(op["yer"], total(self.tip))

    def aspirate(self, place: str, volume: float) -> None:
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


# --------------------------------------------------------------------------
# Planın denetimi: kod yazılmadan ÖNCE, aynı sanal masada
# --------------------------------------------------------------------------
def plan_operations(plan: list[dict]) -> list[dict]:
    """Plan adımlarını robot adımlarına çevirir.

    "karistir" kuyudaki hacmi değiştirmez ama kuyuda o kadar sıvı olmalıdır;
    yoksa robot hava çeker. Bu yüzden çekip aynı kuyuya geri boşaltma olarak
    eklenir: boş ya da az dolu kuyuyu karıştırmak plan aşamasında yakalanır.
    Pipetin üst sınırı burada denetlenmez: büyük hacmi birkaç seferde taşımak
    Yürütücünün işidir.
    """
    operations = []
    for step in plan:
        if step["islem"] == "karistir":
            operations += [
                {"op": "uc_al"},
                {"op": "cek", "yer": step["kaynak"], "ul": step["hacim_ul"], "karistirma": True},
                {"op": "bosalt", "yer": step["kaynak"], "ul": step["hacim_ul"]},
                {"op": "uc_birak"},
            ]
            continue
        target = TRASH if step["islem"] == "at" else step["hedef"]
        operations += [
            {"op": "uc_al"},
            {"op": "cek", "yer": step["kaynak"], "ul": step["hacim_ul"], "karistirma": False},
            {"op": "bosalt", "yer": target, "ul": step["hacim_ul"]},
            {"op": "uc_birak"},
        ]
    return operations


def check_plan(plan: list[dict]) -> tuple[list[str], dict[str, dict[str, float]]]:
    """(fiziksel sorunlar, her kuyunun son içeriği) döndürür.

    Dil modelleri kuyu hacimlerini kafadan toplarken yanılıyor (örneğin seri
    dilüsyonda kuyuda 100 yerine 50 µL kalması). Bu yüzden toplamı kod yapar;
    RAG Doğrulayıcı yalnızca bu sayıları talimatla karşılaştırır.
    """
    bench = Bench()
    for op in plan_operations(plan):
        bench.apply(op)
    return list(dict.fromkeys(bench.problems)), bench.products()


def describe_contents(products: dict[str, dict[str, float]]) -> str:
    """Kuyuların son içeriğini okunur metne çevirir: "plate A1: 100 µL (su 50, boya 50)"."""
    return "\n".join(content_line(place, content)
                     for place, content in sorted(products.items())) or "(hiçbir kuyu dolmuyor)"


def content_line(place: str, content: dict[str, float]) -> str:
    parts = ", ".join(
        f"{reagent_name(well)} {amount:g}"
        for well, amount in sorted(content.items())
        if amount > 0.01
    )
    return f"{place}: {total(content):g} µL ({parts})"


def reagent_name(well: str) -> str:
    return lab.REAGENTS[well]["name"] if well in lab.REAGENTS else well


def describe_contents_detailed(products: dict[str, dict[str, float]]) -> str:
    """describe_contents + her reaktifin oranı ve genel toplam. HEPSİ KODLA hesaplanır.

    RAG Doğrulayıcı bölme ve çarpma yapmasın diye oranlar burada çıkarılır: dil
    modelleri "1:2 seyreltme", "1/256", "her kuyuda 100 µL" gibi hedefleri kendi
    hesaplarıyla karşılaştırırken yanılıyor (60 koşuluk değerlendirmede dört yanlış
    ret bu yüzden oldu). Satırın başı describe_contents ile aynıdır.

    Örnek satır:
        plate A1: 100 µL (su 50, kırmızı boya 50) → oranlar: su %50 (1:2), kırmızı boya %50 (1:2)
    """
    lines = []
    for place, content in sorted(products.items()):
        line = content_line(place, content)
        amount_total = total(content)
        shares = ", ".join(
            f"{reagent_name(well)} %{100 * amount / amount_total:.4g}"
            f" (1:{amount_total / amount:.4g})"
            for well, amount in sorted(content.items())
            if amount > 0.01
        )
        lines.append(f"{line} → oranlar: {shares}" if shares and amount_total else line)
    if not lines:
        return "(hiçbir kuyu dolmuyor)"
    filled = len(products)
    moved = sum(total(content) for content in products.values())
    lines.append(f"TOPLAM: {filled} kuyu doluyor; bu kuyulardaki sıvı {moved:g} µL.")
    return "\n".join(lines)
