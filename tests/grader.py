"""
tests/grader.py - "Deney doğru yapıldı mı?" sorusunu cevaplar. LLM yok.

Robot adımları safety/physical.py'deki Bench ile tek tek uygulanır ve her
kuyuda sonunda ne olduğu, beklenenle karşılaştırılır.

Çekilen hacimlerin toplamına değil SON İÇERİĞE bakıyoruz: distribute() 400 µL
dağıtmak için 440 µL çeker, transfer() 400; ikisi de doğru deneydir.

grade()           -> doğru mu (evet/hayır) ve neden
scores()          -> öneri raporundaki F1 ve nRMSE (ne kadar yakın?)
plan_is_correct() -> doğrulama katmanının kararlarını puanlamak için
"""

import math

from safety.physical import TOLERANCE_UL, Bench, plan_operations, total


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


# --------------------------------------------------------------------------
# Öneri raporundaki ölçüler: F1 (prosedür doğruluğu) ve nRMSE (sayısal hata)
# --------------------------------------------------------------------------
def scores(products: dict, expected: dict) -> tuple[float, float]:
    """(F1, nRMSE) döndürür.

    F1   : "öğe" = beklenen bir kuyu (karışım testinde bir karışım, toplam testinde
           aktarılan toplam). Doğru öğe = içeriği beklenenle aynı (same()).
           kesinlik = doğru / üretilen, duyarlılık = doğru / beklenen.
    nRMSE: her (kuyu, reaktif) için µL farklarının karekök ortalaması, beklenen
           hacimlerin ortalamasına bölünür. 0 = kusursuz; hiçbir şey yapılmasaydı
           yaklaşık 1 olurdu.
    """
    pairs, correct, produced, wanted = match(products, expected)
    precision = correct / produced if produced else 0.0
    recall = correct / wanted if wanted else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    errors = [
        found.get(key, 0) - want.get(key, 0)
        for found, want in pairs
        for key in {*found, *want}
    ]
    expected_values = [v for _, want in pairs for v in want.values() if v > 0]
    rmse = math.sqrt(sum(e * e for e in errors) / len(errors)) if errors else 0.0
    norm = sum(expected_values) / len(expected_values) if expected_values else 1.0
    return f1, rmse / norm


def match(products: dict, expected: dict) -> tuple[list[tuple[dict, dict]], int, int, int]:
    """Bulunanla beklenenleri eşleştirir: (çiftler, doğru, üretilen, beklenen sayısı)."""
    if expected["tur"] == "kuyular":
        wanted = expected["kuyular"]
        places = sorted({*wanted, *products})
        pairs = [(products.get(p, {}), wanted.get(p, {})) for p in places]
        correct = sum(p in products and same(products[p], wanted[p]) for p in wanted)
        return pairs, correct, len(products), len(wanted)

    if expected["tur"] == "karisimlar":
        # Önce birebir tutanlar (compare() gibi), kalan beklenenler en yakın kuyuyla.
        remaining = list(products.values())
        unmatched, pairs = [], []
        for want in expected["karisimlar"]:
            found = next((c for c in remaining if same(c, want)), None)
            if found is None:
                unmatched.append(want)
            else:
                remaining.remove(found)
                pairs.append((found, want))
        correct = len(pairs)
        for want in unmatched:
            found = min(remaining, key=lambda c: squared_error(c, want), default={})
            if found:
                remaining.remove(found)
            pairs.append((found, want))
        pairs += [(extra, {}) for extra in remaining]  # fazladan karışımlar da hatadır
        return pairs, correct, len(products), len(expected["karisimlar"])

    if expected["tur"] == "toplam":
        moved = sum(total(c) for c in products.values())
        ok = abs(moved - expected["toplam_ul"]) <= TOLERANCE_UL
        return [({"toplam": moved}, {"toplam": expected["toplam_ul"]})], int(ok), int(bool(products)), 1

    raise ValueError(f"bilinmeyen beklenen türü: {expected['tur']}")


def squared_error(a: dict, b: dict) -> float:
    return sum((a.get(k, 0) - b.get(k, 0)) ** 2 for k in {*a, *b})


def plan_is_correct(plan: list[dict], expected: dict) -> bool:
    """Plan, olduğu gibi uygulansaydı beklenen sonucu verir miydi?

    Doğrulama katmanının (fiziksel denetim + RAG Doğrulayıcı) kararlarını puanlamak
    için: hatalı planı reddetmek doğru karar, doğru planı reddetmek yanlış ret.
    """
    ok, _, _ = grade(plan_operations(plan), expected)
    return ok
