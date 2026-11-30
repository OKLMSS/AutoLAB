"""
eval_report.py - results/results.csv'den özet tablo ve grafikler üretir. LLM yok.

Çalıştırma:  python eval_report.py   (run_eval.py de en sonda çağırır)
Çıktı:       results/ozet.md, results/grafik_basari.png, results/grafik_istek.png
"""

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # pencere açma, yalnızca dosyaya çiz
import matplotlib.pyplot as plt

COLOR = "#257de0"
INK, INK_SOFT, GRID = "#191919", "#666666", "#e5e5e5"


def build(out: Path, total: int = 15) -> None:
    path = out / "results.csv"
    if not path.exists():
        print("Henüz sonuç yok, özet üretilmedi.")
        return
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    if not rows:
        print("results.csv boş, özet üretilmedi.")
        return
    tests = sorted({r["test"] for r in rows})

    (out / "ozet.md").write_text(summary(rows, tests, total), encoding="utf-8")
    success_chart(rows, tests, out / "grafik_basari.png")
    request_chart(rows, tests, out / "grafik_istek.png")
    print(f"Özet: {out / 'ozet.md'} ({len(rows)}/{total} koşu)")


# --------------------------------------------------------------------------
# Hesaplar (CSV'den her şey metin olarak gelir: "True", "2", "3.5")
# --------------------------------------------------------------------------
def select(rows: list[dict], test: str | None = None) -> list[dict]:
    return [r for r in rows if test in (None, r["test"])]


def count(rows: list[dict], column: str) -> int:
    return sum(r[column] == "True" for r in rows)


def ratio(rows: list[dict], column: str) -> str:
    if not rows:
        return "-"
    k = count(rows, column)
    return f"{k}/{len(rows)} (%{100 * k / len(rows):.0f})"


def mean(rows: list[dict], column: str) -> str:
    return f"{sum(float(r[column]) for r in rows) / len(rows):.1f}" if rows else "-"


def table(header: list[str], body: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(line) + " |" for line in body]
    return "\n".join(lines)


def summary(rows: list[dict], tests: list[str], total: int) -> str:
    parts = ["# Değerlendirme özeti", f"Model: {rows[0]['model']}. Koşu: {len(rows)}/{total}."]
    if len(rows) < total:
        parts.append(f"> **EKSİK VERİ:** {total - len(rows)} koşu henüz yapılmadı; sonuç çıkarma.")

    parts += ["## Genel", table(
        ["Başarı", "Simülatörde hatasız", "RAG reddiyle biten", "Yeniden plan (ort.)",
         "Düzeltme turu (ort.)", "Onay doğru", "LLM çağrısı (ort.)", "Süre s (ort.)"],
        [[ratio(rows, "basari"), ratio(rows, "kod_hatasiz"), ratio(rows, "rag_ret"),
          mean(rows, "yeniden_plan"), mean(rows, "duzeltme_turu"), ratio(rows, "onay_dogru"), mean(rows, "llm_cagri"),
          mean(rows, "sure_s")]])]
    parts.append(
        "Başarı = simülatörde hatasız **ve** kuyuların son içeriği doğru. RAG reddiyle biten = "
        "plan, düzeltildikten sonra da fiziksel denetimden ya da RAG Doğrulayıcıdan geçemedi "
        "(görevler yapılabilir; ret ya planın gerçekten yanlış olduğunu ya da yanlış reddi "
        "gösterir, ayırmak için eval_raw kayıtlarına bakılır). Yeniden plan = RAG reddinden "
        "sonra Ana ajanın planı düzelttiği tur. Onay doğru = "
        "insan onayı yalnızca kritik testte (T5) istendi. Süreye limit beklemeleri dahil değildir."
    )

    body = [[t, ratio(select(rows, t), "basari"), ratio(select(rows, t), "rag_ret"),
             mean(select(rows, t), "duzeltme_turu"), mean(select(rows, t), "llm_cagri")]
            for t in tests]
    parts += ["## Teste göre", table(
        ["Test", "Başarı", "RAG reddi", "Düzeltme turu (ort.)", "LLM çağrısı (ort.)"], body)]

    failed = [r for r in rows if r["basari"] != "True"]
    if failed:
        body = [[r["test"], r["tekrar"], r["neden"].replace("|", "/")[:160]] for r in failed]
        parts += ["## Başarısız koşular", table(["Test", "Tekrar", "Neden"], body)]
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


def success_chart(rows: list[dict], tests: list[str], path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7, 3.6), dpi=150)
    for j, test in enumerate(tests):
        r = select(rows, test)
        rate = 100 * count(r, "basari") / len(r) if r else 0
        ax.bar(j, rate, 0.55, color=COLOR)
        # "0/3" ile "hiç koşulmadı" aynı görünmesin.
        text = f"{count(r, 'basari')}/{len(r)}" if r else "yok"
        ax.text(j, rate + 2, text, ha="center", va="bottom", fontsize=9, color=INK)
    ax.set_xticks(range(len(tests)), tests)
    ax.set_ylim(0, 112)
    ax.set_yticks([0, 25, 50, 75, 100], ["0", "25", "50", "75", "%100"])
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    clean_axes(ax)
    ax.set_title("Teste göre başarı (başarılı koşu / toplam)", loc="left", color=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def request_chart(rows: list[dict], tests: list[str], path: Path) -> None:
    """Tek ölçü, tek renk: teste göre koşu başına ortalama LLM çağrısı."""
    fig, ax = plt.subplots(figsize=(7, 2.8), dpi=150)
    for y, test in enumerate(tests):
        r = select(rows, test)
        value = float(mean(r, "llm_cagri")) if r else 0
        ax.barh(y, value, 0.5, color=COLOR)
        text = f"{value:.1f}  (n={len(r)})" if r else "yok"
        ax.text(value + 0.05, y, text, va="center", fontsize=9, color=INK)
    ax.set_yticks(range(len(tests)), tests)
    ax.invert_yaxis()
    ax.set_xlim(left=0)
    ax.margins(x=0.2)
    ax.set_xticks([])  # değerler çubukların ucunda yazıyor
    clean_axes(ax)
    ax.spines["bottom"].set_visible(False)
    ax.set_title("Koşu başına ortalama LLM çağrısı", loc="left", color=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    build(Path(__file__).parent / "results")
