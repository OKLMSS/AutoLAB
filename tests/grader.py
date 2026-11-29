"""
tests/grader.py - "Deney doğru yapıldı mı?" sorusunu cevaplar. LLM yok.

Robot adımları safety/physical.py'deki Bench ile tek tek uygulanır ve her
kuyuda sonunda ne olduğu, beklenenle karşılaştırılır.

Çekilen hacimlerin toplamına değil SON İÇERİĞE bakıyoruz: distribute() 400 µL
dağıtmak için 440 µL çeker, transfer() 400; ikisi de doğru deneydir.
"""

from safety.physical import TOLERANCE_UL, Bench, total


def same(a: dict, b: dict) -> bool:
    """İki kuyu içeriği aynı mı? (her reaktifte en fazla 0.1 µL ya da %2 fark)

    Sabit 0.5 µL tolerans kaba kalırdı: 1/256 seyreltmede kuyuda yalnızca
    0.39 µL boya var; hiç boya olmasa bile "aynı" sayılırdı.
    """
    for key in {*a, *b}:
        x, y = a.get(key, 0), b.get(key, 0)
        if abs(x - y) > max(0.1, 0.02 * max(x, y)):
            return False
    return True


def grade(operations: list[dict], expected: dict) -> tuple[bool, str, Bench]:
    """(doğru mu, neden, masa) döndürür."""
    bench = Bench()
    for op in operations:
        bench.apply(op)

    problems = list(dict.fromkeys(bench.problems))  # tekrarları at, sırayı koru
    problems += compare(bench.products(), expected)
    return not problems, "; ".join(problems), bench


def compare(products: dict, expected: dict) -> list[str]:
    if expected["tur"] == "kuyular":
        problems = []
        wanted = expected["kuyular"]
        for place in sorted({*wanted, *products}):
            if not same(products.get(place, {}), wanted.get(place, {})):
                problems.append(
                    f"{place}: beklenen {show(wanted.get(place, {}))}, "
                    f"bulunan {show(products.get(place, {}))}"
                )
        return problems

    if expected["tur"] == "karisimlar":
        # Hangi kuyuda olduğu serbest; her karışım tam bir kez bulunmalı.
        remaining = list(products.values())
        problems = []
        for wanted in expected["karisimlar"]:
            match = next((c for c in remaining if same(c, wanted)), None)
            if match is None:
                problems.append(f"karışım yok: {show(wanted)}")
            else:
                remaining.remove(match)
        problems += [f"fazladan karışım: {show(c)}" for c in remaining]
        return problems

    if expected["tur"] == "toplam":
        moved = sum(total(c) for c in products.values())
        if abs(moved - expected["toplam_ul"]) > TOLERANCE_UL:
            return [f"aktarılan {moved:g} µL, beklenen {expected['toplam_ul']} µL"]
        return []

    raise ValueError(f"bilinmeyen beklenen türü: {expected['tur']}")


def show(content: dict) -> str:
    return "+".join(f"{k}:{v:.4g}" for k, v in sorted(content.items()) if v > 0.01) or "boş"
