"""
run_eval.py - Birleşik sistemin değerlendirmesi: 5 test x 3 tekrar = 15 koşu.

Çalıştırma (venv açıkken):
    python run_eval.py                    (Gemini'de en fazla 20 istek, Groq'ta sınırsız)
    python run_eval.py --max-istek 30     (bu çalıştırmada en fazla 30 istek; 0 = sınırsız)

KALDIĞI YERDEN DEVAM EDER: biten her koşu hemen results/results.csv'ye yazılır,
tekrar çalıştırınca yalnızca eksikler koşulur. Kota biterse durur; yarım kalan
koşu YAZILMAZ (LLM'e ulaşamamak sistemin başarısızlığı değildir).

Sıra: önce bütün testlerin 1. tekrarı. Yarıda kalınsa da her test ölçülmüş olur.
"""

import argparse
import contextlib
import csv
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import eval_report
import llm
import orchestrator
from agents.manager import failure_reason
from hal.opentrons_adapter import parse_operations
from rag.retriever import RagError
from safety.nodes import STAGE_PLAN, auto_approver
from tests.grader import grade

ROOT = Path(__file__).parent
EXPERIMENTS = json.loads((ROOT / "tests" / "experiments.json").read_text(encoding="utf-8"))
REPEATS = 3
REQUEST_INTERVAL_S = 7   # iki LLM isteği arası

# Hatasız bir koşunun harcadığı istek: Ana ajan (plan) + RAG Doğrulayıcı + Yürütücü.
# Başlamaya değer mi hesabı için; düzeltme ve başarısızlık açıklaması bunun üstüne eklenir.
RUN_COST = 3

COLUMNS = [
    "test", "tekrar", "model", "tarih",
    "basari", "kod_hatasiz", "hacim_dogru", "neden",
    "rag_ret", "yeniden_plan", "duzeltme_turu",
    "onay_beklenen", "onay_tetiklendi", "onay_dogru",
    "llm_cagri", "llm_istek", "uc_sayisi", "rezervuardan_ul", "sure_s",
]


def run_once(experiment: dict) -> tuple[dict, dict]:
    """Bir koşu yapar; (metrikler, ham kayıt) döndürür."""
    llm.reset_stats()
    start = time.monotonic()
    state = orchestrator.run(experiment["talimat"], approver=auto_approver)
    # Limit beklemeleri sistemin hızı değildir; süreden düşüyoruz.
    duration = time.monotonic() - start - llm.stats["wait_s"]

    result = state["run_result"]
    ran = state["durum"] == "bitti"
    correct, reason, bench = score(result.log, experiment) if ran else (False, "", None)
    if not ran:
        reason = failure_reason(state)

    # Kritik uyarı ya plan aşamasında ya da çalışan kodun denetiminde verilmiştir.
    triggered = STAGE_PLAN in state["onaylar"] or bool(state["run_ihlalleri"])
    report = state["rag_raporu"]
    row = {
        "test": experiment["id"],
        "model": llm.model_name(),
        "tarih": datetime.now().astimezone().isoformat(timespec="seconds"),
        "basari": ran and correct,
        "kod_hatasiz": ran,
        "hacim_dogru": correct,
        "neden": reason.replace("\n", " ")[:300],
        # Görevler yapılabilir; ret ya planın yanlışlığını ya da yanlış reddi gösterir (eval_raw).
        # Görevi bitiren son ret; düzeltilen retler yeniden_plan'da sayılır.
        "rag_ret": report is not None and not report["uygun"],
        "yeniden_plan": state["yeniden_plan"],
        "duzeltme_turu": max(state["deneme_sayisi"] - 1, 0),
        "onay_beklenen": experiment["kritik_onay_beklenir"],
        "onay_tetiklendi": triggered,
        "onay_dogru": triggered == experiment["kritik_onay_beklenir"],
        "llm_cagri": llm.stats["calls"],
        "llm_istek": llm.stats["requests"],
        "uc_sayisi": bench.tips_used if bench else "",
        "rezervuardan_ul": round(bench.drawn_ul, 1) if bench else "",
        "sure_s": round(duration, 1),
    }
    raw = {
        "talimat": experiment["talimat"],
        "plan": state["plan"],
        "rag_istegi": state["rag_istegi"],
        "rag_reddi": state["rag_reddi"],
        "rag_raporu": report,
        "kod": state["kod"],
        "log": result.log if result is not None else [],
        "hata": result.error if result is not None else None,
        "onaylar": state["onaylar"],
        "sonuc_mesaji": state["sonuc_mesaji"],
        "gecmis": state["gecmis"],
    }
    return row, raw


def score(log: list[str], experiment: dict):
    try:
        return grade(parse_operations(log), experiment["beklenen"])
    except ValueError as exc:
        return False, f"puanlanamadı: {exc}", None


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def save(row: dict, raw: dict, out: Path) -> None:
    raw_dir = out / "eval_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    name = f"{row['test']}_{row['tekrar']}.json"
    (raw_dir / name).write_text(
        json.dumps({**row, **raw}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    path = out / "results.csv"
    is_new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        if is_new:
            writer.writeheader()
        writer.writerow(row)


def check_ready(rows: list[dict], out: Path) -> None:
    """Koşulara başlamadan önce: sonuçlar karışmasın, yazılamayıp kaybolmasın."""
    if rows and "sistem" in rows[0]:
        sys.exit(
            "results.csv eski (üç sistemli) karşılaştırmadan kalma. "
            "Dosyayı ve eval_raw klasörünü başka yere taşı."
        )
    other_models = {r["model"] for r in rows} - {llm.model_name()}
    if other_models:
        sys.exit(
            f"results.csv {other_models} ile ölçülmüş, şimdiki model {llm.model_name()}. "
            "Karışık modelle karşılaştırma yapılamaz; dosyayı taşı ya da modeli geri al."
        )
    instructions = {e["id"]: e["talimat"] for e in EXPERIMENTS}
    for r in rows:
        path = out / "eval_raw" / f"{r['test']}_{r['tekrar']}.json"
        if not path.exists():
            continue
        if json.loads(path.read_text(encoding="utf-8"))["talimat"] != instructions.get(r["test"]):
            sys.exit(
                f"{r['test']} talimatı değişmiş ama results.csv'de eski talimatla ölçülmüş "
                "satır var. O satırları sil ya da talimatı geri al."
            )


def check_writable(out: Path) -> None:
    """Excel'de açık dosyaya yazılamaz; koşudan (ve kotadan) ÖNCE anlayalım."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / "results.csv"
    if path.exists():
        try:
            path.open("a", encoding="utf-8").close()
        except PermissionError:
            sys.exit("results.csv'ye yazılamıyor. Excel'de açıksa kapatıp tekrar çalıştır.")


@contextlib.contextmanager
def only_one(out: Path):
    """Aynı anda iki değerlendirme çalışmasın: satırlar çiftlenir, kota boşa gider.

    Kilidi işletim sistemi tutar; program çökse bile kendiliğinden açılır.
    """
    out.mkdir(parents=True, exist_ok=True)
    with (out / "run_eval.lock").open("w") as file:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit("Başka bir run_eval.py zaten çalışıyor; bitmesini bekle.")
        yield


def run_all(out: Path, max_requests: int) -> None:
    rows = read_rows(out / "results.csv")
    check_ready(rows, out)
    done = {(r["test"], int(r["tekrar"])) for r in rows}
    used = 0
    for repeat in range(1, REPEATS + 1):
        for experiment in EXPERIMENTS:
            if (experiment["id"], repeat) in done:
                continue
            if max_requests and used + RUN_COST > max_requests:
                print(f"İstek sınırı ({max_requests}) doldu, {used} istek kullanıldı.")
                return
            check_writable(out)
            print(f"{experiment['id']} tekrar {repeat} ...", end=" ", flush=True)
            try:
                row, raw = run_once(experiment)
            except llm.LLMError as exc:
                print(f"\nLLM'e ulaşılamadı, koşu yazılmadı: {str(exc)[:300]}")
                print("Daha sonra aynı komutla devam et.")
                return
            used += row["llm_istek"]
            row["tekrar"] = repeat
            save(row, raw, out)
            print("başarılı" if row["basari"] else f"BAŞARISIZ: {row['neden'][:100]}")
    print("Bütün koşular tamam.")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Değerlendirme koşuları")
    # Varsayılan: sağlayıcının ücretsiz günlük sınırı (bilinmiyorsa 0 = sınırsız).
    default_limit = llm.DAILY_REQUEST_LIMITS.get(llm.PROVIDER, 0)
    parser.add_argument("--max-istek", type=int, default=default_limit, help="0 = sınırsız")
    args = parser.parse_args()

    out = ROOT / "results"
    llm.min_interval_s = REQUEST_INTERVAL_S
    with only_one(out):
        try:
            run_all(out, args.max_istek)
        except RagError as exc:
            print(f"\n{exc}")
        except KeyboardInterrupt:
            print("\nCtrl+C: durduruldu. Yarım kalan koşu yazılmadı; aynı komutla devam et.")
    eval_report.build(out, total=len(EXPERIMENTS) * REPEATS)


if __name__ == "__main__":
    main()
