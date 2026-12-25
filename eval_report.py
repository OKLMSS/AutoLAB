"""
eval_report.py - results/results.csv'den karşılaştırma tablosu ve grafikler üretir. LLM yok.

Çalıştırma:  python eval_report.py   (run_eval.py de en sonda çağırır)
Çıktı:       results/ozet.md, results/grafik_basari.png, results/grafik_istek.png

Karşılaştırma koşullara göredir (conditions.py): aynı sistem, bileşenler sırayla
eklenmiş halde. Komşu iki koşulun farkı, eklenen bileşenin katkısıdır.
"""

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # pencere açma, yalnızca dosyaya çiz
import matplotlib.pyplot as plt

from conditions import CONDITIONS, DEFAULT

# Koşul renkleri SABİT: hangi koşullar ölçülmüş olursa olsun aynı koşul aynı renkte.
# Kategorik paletin ilk dört rengi (renk körlüğü denetiminden geçti). Turuncu, su yeşili
# ve sarı beyaz zeminde 3:1 kontrastın altında; bu yüzden her çubuğun değeri yazılır
# ve aynı sayılar ozet.md'de tablo olarak da vardır.
COLORS = {
    "yalniz_llm": "#257de0",
    "klasik_rag": "#f47230",
    "rag_fiziksel": "#00b894",
    "rag_dogrulayici": "#f2a600",
}
SINGLE = "#257de0"  # tek ölçülü grafik: tek renk
INK, INK_SOFT, GRID = "#191919", "#666666", "#e5e5e5"


def build(out: Path, total: int | None = None) -> None:
    """total: beklenen koşu sayısı (eksik veri uyarısı için); None ise uyarı yok."""
    path = out / "results.csv"
    if not path.exists():
        print("Henüz sonuç yok, özet üretilmedi.")
        return
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    if not rows:
        print("results.csv boş, özet üretilmedi.")
        return
    for r in rows:
        # Eski sonuç dosyalarında koşul sütunu yok: onlar tam sistemle ölçüldü.
        if not r.get("kosul"):
            r["kosul"] = DEFAULT
    tests = sorted({r["test"] for r in rows})
    conditions = present_conditions(rows)

    (out / "ozet.md").write_text(summary(rows, tests, conditions, total), encoding="utf-8")
    success_chart(rows, tests, conditions, out / "grafik_basari.png")
    request_chart(rows, conditions, out / "grafik_istek.png")
    print(f"Özet: {out / 'ozet.md'} ({len(rows)}{f'/{total}' if total else ''} koşu)")


def present_conditions(rows: list[dict]) -> list[str]:
    """Ölçülmüş koşullar, conditions.py sırasıyla (K1, K2, ...)."""
    seen = {r["kosul"] for r in rows}
    return [c for c in CONDITIONS if c in seen] + sorted(seen - set(CONDITIONS))


def name(kosul: str) -> str:
    return CONDITIONS[kosul]["ad"] if kosul in CONDITIONS else kosul


def short(kosul: str) -> str:
    """Tablo başlığı için kısa ad: "K1"."""
    return name(kosul).split()[0]


# --------------------------------------------------------------------------
# Hesaplar (CSV'den her şey metin olarak gelir: "True", "2", "3.5")
# --------------------------------------------------------------------------
def select(rows: list[dict], test: str | None = None, kosul: str | None = None) -> list[dict]:
    return [r for r in rows if test in (None, r["test"]) and kosul in (None, r["kosul"])]


def count(rows: list[dict], column: str) -> int:
    return sum(r.get(column) == "True" for r in rows)


def ratio(rows: list[dict], column: str) -> str:
    if not rows:
        return "-"
    k = count(rows, column)
    return f"{k}/{len(rows)} (%{100 * k / len(rows):.0f})"


def values(rows: list[dict], column: str) -> list[float]:
    """Sütunun dolu hücreleri. Boş hücre "ölçülmedi" demektir (eski sonuçlarda sütun yok)."""
    return [float(r[column]) for r in rows if r.get(column) not in (None, "")]


def mean(rows: list[dict], column: str, digits: int = 1, show_n: bool = False) -> str:
    found = values(rows, column)
    if not found:
        return "-"
    text = f"{sum(found) / len(found):.{digits}f}"
    return f"{text} (n={len(found)})" if show_n and len(found) < len(rows) else text


def ran_ok(rows: list[dict]) -> str:
    """Simülatörde hatasız, yalnızca koda ulaşan koşular içinde (plan reddinde kod yoktur)."""
    if rows and "kod_yazildi" not in rows[0]:
        return ratio(rows, "kod_hatasiz")  # eski sonuç dosyası: ayrım yapılamıyor
    return ratio([r for r in rows if r["kod_yazildi"] == "True"], "kod_hatasiz")


def blocking(rows: list[dict]) -> str:
    """Hatalı plan engelleme: doğrulama katmanının gördüğü hatalı planlardan reddettikleri."""
    wrong, blocked = sum(values(rows, "hatali_plan")), sum(values(rows, "engellenen"))
    if not wrong:
        return "-"
    return f"{blocked:.0f}/{wrong:.0f} (%{100 * blocked / wrong:.0f})"


def total_of(rows: list[dict], column: str) -> str:
    found = values(rows, column)
    return f"{sum(found):.0f}" if found else "-"


def report_header(rows: list[dict], tests: list[str], total: int | None) -> str:
    """Özetin başlığı: hangi model, kaç koşu, hangi tarihte, hangi sürümlerle.

    Bir ölçüm sonucunun yeniden üretilebilmesi için bunların raporla birlikte
    durması gerekir.
    """
    dates = sorted(r["tarih"][:10] for r in rows if r.get("tarih"))
    span = "" if not dates else (dates[0] if dates[0] == dates[-1] else f"{dates[0]} – {dates[-1]}")
    try:
        from opentrons import __version__ as opentrons_version
    except Exception:
        opentrons_version = "?"
    lines = [
        f"- **Model:** {rows[0]['model']}",
        f"- **Koşu:** {len(rows)}" + (f"/{total}" if total else ""),
        f"- **Test seti:** {len(tests)} görev ({', '.join(tests)})",
        f"- **Tarih:** {span}",
        f"- **opentrons:** {opentrons_version}  ·  **Python:** "
        f"{sys.version_info.major}.{sys.version_info.minor}",
        "- **Tohum (seed):** ayarlanmaz; model varsayılan örneklemesiyle çalışır, bu yüzden "
        "koşular birebir yinelenmez. Değişkenlik tekrarlarla ölçülür.",
    ]
    return "\n".join(lines)


def false_reject_rate(rows: list[dict]) -> str:
    """Yanlış ret oranı: yanlış reddedilen doğru plan / görülen doğru plan."""
    seen = sum(int(r.get("dogru_plan") or 0) for r in rows)
    wrong = sum(int(r.get("yanlis_ret") or 0) for r in rows)
    if not seen:
        return f"{wrong}"
    return f"{wrong}/{seen} (%{round(100 * wrong / seen)})"


def table(header: list[str], body: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(line) + " |" for line in body]
    return "\n".join(lines)


def summary(rows: list[dict], tests: list[str], conditions: list[str], total: int | None) -> str:
    parts = ["# Değerlendirme özeti", report_header(rows, tests, total)]
    if total and len(rows) < total:
        parts.append(f"> **EKSİK VERİ:** {total - len(rows)} koşu henüz yapılmadı; sonuç çıkarma.")

    body = []
    for kosul in conditions:
        r = select(rows, kosul=kosul)
        body.append([name(kosul), ratio(r, "basari"), mean(r, "f1", 2),
                     mean(r, "nrmse", 3, show_n=True), blocking(r), false_reject_rate(r),
                     mean(r, "duzeltme_turu"), mean(r, "llm_cagri"), mean(r, "sure_s")])
    parts += ["## Karşılaştırma", table(
        ["Koşul", "Başarı", "F1 (ort.)", "nRMSE (ort.)", "Hatalı plan engelleme",
         "Yanlış ret", "Düzeltme turu (ort.)", "LLM çağrısı (ort.)", "Süre s (ort.)"], body)]
    parts.append(
        "Aynı sistem, aynı model ve aynı testler; her koşul bir öncekine tek bileşen ekler. "
        "K1→K2 farkı Yürütücüye verilen dokümanların (klasik RAG), K2→K3 farkı planın kodla "
        "fiziksel denetiminin, K3→K4 farkı RAG Doğrulayıcı ajanın katkısıdır.\n\n"
        "Başarı = simülatörde hatasız **ve** kuyuların son içeriği doğru. F1 = prosedür "
        "doğruluğu (beklenen kuyular ya da karışımlar ile üretilenlerin kesinlik ve "
        "duyarlılığından; protokol üretilmeyen koşuda 0). nRMSE = her kuyu ve reaktif için µL "
        "farklarının karekök ortalaması / beklenen hacimlerin ortalaması; yalnızca çalışan "
        "protokollerde ölçülür (n). Hatalı plan engelleme = uygulansa yanlış sonuç verecek "
        "planlardan doğrulama katmanının reddettikleri (halüsinasyon engellemenin bu projedeki "
        "karşılığı); K1 ve K2'de doğrulama kapalı olduğu için 0'dır, hatalı planların etkisi "
        "orada Başarı ve F1'den okunur. Yanlış ret = doğrulama katmanının gördüğü doğru "
        "planlardan reddettikleri (yanlış reddedilen / görülen doğru plan); doğrulamanın kapalı "
        "olduğu koşullarda plan hiç reddedilmediği için 0'dır. Bu oran, engelleme oranının "
        "yanındaki maliyettir: ikisi birlikte okunmalıdır. Süreye limit beklemeleri dahil "
        "değildir."
    )

    body = [[t] + [ratio(select(rows, t, c), "basari") for c in conditions] for t in tests]
    parts += ["## Teste göre başarı", table(["Test"] + [short(c) for c in conditions], body)]

    body = []
    for kosul in conditions:
        r = select(rows, kosul=kosul)
        body.append([name(kosul), ratio(r, "kod_yazildi"), ran_ok(r), ratio(r, "rag_ret"),
                     mean(r, "yeniden_plan"), ratio(r, "onay_dogru")])
    parts += ["## Ayrıntılar", table(
        ["Koşul", "Koda ulaşan", "Simülatörde hatasız (koda ulaşanlarda)",
         "Plan reddiyle biten", "Yeniden plan (ort.)", "Onay doğru"], body)]
    parts.append(
        "Koda ulaşan = plan kabul edildi ve Yürütücü kod yazdı; plan reddiyle biten koşularda kod "
        "yoktur, bu yüzden \"simülatörde hatasız\" yalnızca koda ulaşanlar içinde sayılır. "
        "Onay doğru = güvenlik kuralları kritik işlemi yalnızca kritik görevlerde yakaladı "
        "(tehlikeli/pahalı reaktif, sıcaklık, uç sayısı, toplam hacim); "
        "güvenlik katmanı bütün koşullarda açıktır (insana sorulup sorulmadığı `onay_soruldu` "
        "sütunundadır)."
    )

    checked = [r for r in rows if "puanlama_uyusmazligi" in r]
    mismatches = [r for r in checked if r["puanlama_uyusmazligi"].strip()]
    parts.append(
        "## Bağımsız puanlama kontrolü\n\n"
        + ("Bu sonuçlar bağımsız puanlama kontrolünden önce ölçüldü; kontrol çalıştırılmadı."
           if not checked else
           f"{len(checked) - len(mismatches)}/{len(checked)} koşuda, puanlayıcının "
           "(safety/physical.py üzerinden) hesapladığı son kuyu içeriği, ondan bağımsız yazılmış "
           "ikinci hesapla (tests/independent.py) birebir aynı çıktı.")
        + ("" if not mismatches else
           "\n\n" + table(["Koşul", "Test", "Tekrar", "Fark"],
                           [[short(r["kosul"]), r["test"], r["tekrar"],
                             r["puanlama_uyusmazligi"].replace("|", "/")[:160]]
                            for r in mismatches]))
        + ("" if not checked else
           "\n\nSINIRLILIK: iki hesap aynı fiziksel varsayımları paylaşır (sıvılar kuyuda hemen "
          "karışır, uçtaki karışım orantılı boşalır). Bu kontrol kodlama hatasını yakalar, ortak "
          "bir modelleme hatasını yakalamaz; onun için her görevden bir koşu ayrıca elle "
          "doğrulanmalıdır.")
    )

    failed = [r for r in rows if r["basari"] != "True"]
    if failed:
        body = [[short(r["kosul"]), r["test"], r["tekrar"], r["neden"].replace("|", "/")[:160]]
                for r in failed]
        parts += ["## Başarısız koşular", table(["Koşul", "Test", "Tekrar", "Neden"], body)]
    return "\n\n".join(parts) + "\n"


# --------------------------------------------------------------------------
# Grafikler
# --------------------------------------------------------------------------
def clean_axes(ax) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(length=0, colors=INK_SOFT)
    ax.set_axisbelow(True)


def success_chart(rows: list[dict], tests: list[str], conditions: list[str], path: Path) -> None:
    """Teste göre başarı, her test için koşullar yan yana; en sağda bütün testler."""
    groups = tests + ["Tümü"]
    width = 0.8 / len(conditions)
    fig, ax = plt.subplots(figsize=(8, 3.8), dpi=150)
    for i, kosul in enumerate(conditions):
        for j, group in enumerate(groups):
            r = select(rows, None if group == "Tümü" else group, kosul)
            x = j - 0.4 + width * (i + 0.5)
            if not r:
                ax.text(x, 1, "yok", ha="center", va="bottom", fontsize=6, color=INK_SOFT)
                continue
            rate = 100 * count(r, "basari") / len(r)
            # Beyaz kenar: yan yana çubuklar arasında ince boşluk.
            ax.bar(x, rate, width, color=COLORS.get(kosul, INK_SOFT), edgecolor="white",
                   linewidth=1, label=name(kosul) if j == 0 else None)
            ax.text(x, rate + 1.5, f"{count(r, 'basari')}/{len(r)}", ha="center", va="bottom",
                    fontsize=6, color=INK)
    ax.set_xticks(range(len(groups)), groups)
    ax.set_ylim(0, 118)
    ax.set_yticks([0, 25, 50, 75, 100], ["0", "25", "50", "75", "%100"])
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    clean_axes(ax)
    ax.set_title("Koşula ve teste göre başarı (başarılı koşu / toplam)", loc="left", color=INK)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=2, frameon=False,
              fontsize=8, labelcolor=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def request_chart(rows: list[dict], conditions: list[str], path: Path) -> None:
    """Tek ölçü, tek renk: koşula göre koşu başına ortalama LLM çağrısı (maliyet)."""
    fig, ax = plt.subplots(figsize=(7, 0.6 + 0.55 * len(conditions)), dpi=150)
    for y, kosul in enumerate(conditions):
        r = select(rows, kosul=kosul)
        found = values(r, "llm_cagri")
        value = sum(found) / len(found) if found else 0
        ax.barh(y, value, 0.5, color=SINGLE)
        ax.text(value + 0.05, y, f"{value:.1f}  (n={len(r)})", va="center", fontsize=9, color=INK)
    ax.set_yticks(range(len(conditions)), [name(c) for c in conditions])
    ax.invert_yaxis()
    ax.set_xlim(left=0)
    ax.margins(x=0.25)
    ax.set_xticks([])  # değerler çubukların ucunda yazıyor
    clean_axes(ax)
    ax.spines["bottom"].set_visible(False)
    ax.set_title("Koşu başına ortalama LLM çağrısı", loc="left", color=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import run_eval  # beklenen koşu sayısı oradan (koşul x test x tekrar)

    build(Path(__file__).parent / "results",
          total=len(CONDITIONS) * len(run_eval.EXPERIMENTS) * run_eval.REPEATS)
