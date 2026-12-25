"""
run_eval.py - Birleşik sistemin değerlendirmesi ve karşılaştırması.

Aynı sistem dört koşulda ölçülür (conditions.py): bileşenler sırayla eklenir,
böylece her bileşenin katkısı görülür. 4 koşul x 12 test x 5 tekrar = 240 koşu.

Çalıştırma (venv açıkken):
    python run_eval.py                         (bütün koşullar)
    python run_eval.py --kosul rag_dogrulayici (yalnızca tam sistem; birden çok verilebilir)
    python run_eval.py --max-istek 30          (bu çalıştırmada en fazla 30 istek)

KALDIĞI YERDEN DEVAM EDER: biten her koşu hemen results/results.csv'ye yazılır,
tekrar çalıştırınca yalnızca eksikler koşulur. Kota biterse durur; yarım kalan
koşu YAZILMAZ (LLM'e ulaşamamak sistemin başarısızlığı değildir).

Sıra: önce 1. tekrar; her testte dört koşul art arda koşulur. Yarıda kalınsa da
koşullar aynı testlerle, aynı zaman diliminde ölçülmüş olur (karşılaştırma adil kalır).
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
from conditions import CONDITIONS, request_cost
from agents.manager import failure_reason
from hal.opentrons_adapter import parse_operations
from rag.retriever import RagError
from safety.nodes import auto_approver
from tests.grader import grade, plan_is_correct, scores
from tests.independent import cross_check

ROOT = Path(__file__).parent
EXPERIMENTS = json.loads((ROOT / "tests" / "experiments.json").read_text(encoding="utf-8"))
# Tekrar sayısı 3'ten 5'e çıkarıldı: 15 koşuluk örneklemde %95 güven aralıkları
# 35-40 puan genişliğindeydi ve hiçbir koşul farkı anlamlı çıkmıyordu.
REPEATS = 5
REQUEST_INTERVAL_S = 7   # iki LLM isteği arası

COLUMNS = [
    "kosul", "test", "tekrar", "model", "tarih",
    "basari", "kod_yazildi", "kod_hatasiz", "f1", "nrmse", "neden",
    "rag_ret", "yeniden_plan", "hatali_plan", "engellenen", "dogru_plan", "yanlis_ret",
    "duzeltme_turu", "puanlama_uyusmazligi",
    "onay_beklenen", "onay_tetiklendi", "onay_soruldu", "onay_dogru",
    "llm_cagri", "llm_istek", "sure_s",
]


def run_once(experiment: dict, kosul: str) -> tuple[dict, dict]:
    """Bir koşu yapar; (metrikler, ham kayıt) döndürür."""
    llm.reset_stats()
    start = time.monotonic()
    state = orchestrator.run(experiment["talimat"], approver=auto_approver, kosul=kosul)
    # Limit beklemeleri sistemin hızı değildir; süreden düşüyoruz.
    duration = time.monotonic() - start - llm.stats["wait_s"]

    result = state["run_result"]
    expected = experiment["beklenen"]
    ran = state["durum"] == "bitti"
    correct, reason, bench = score(result.log, experiment) if ran else (False, "", None)
    if not ran:
        reason = failure_reason(state)
    # F1: protokol üretilmediyse 0 (prosedür yapılmadı). nRMSE yalnızca çalışan
    # protokolde ölçülür; boş bırakılan hücre "ölçülmedi" demektir.
    f1, nrmse = scores(bench.products(), expected) if bench else (0.0, None)

    # Güvenlik kuralı kritik işlemi yakaladı mı? Plan aşamasında (safety düğümü) ya da
    # çalışan kodun denetiminde. İnsana sorulup sorulmadığı ayrıca kaydedilir: RAG planı
    # reddederse soru hiç gelmez ama kural yine de doğru çalışmış olabilir.
    detected = any(
        item["dugum"] == "safety" and item["onay_nedenleri"] for item in state["gecmis"]
    ) or bool(state["run_ihlalleri"])
    wrong_plans, blocked, right_plans, false_rejects = verifier_scores(state, expected)
    mismatch = scoring_mismatch(result, bench)
    report = state["rag_raporu"]
    row = {
        "kosul": kosul,
        "test": experiment["id"],
        "model": llm.model_name(),
        "tarih": datetime.now().astimezone().isoformat(timespec="seconds"),
        "basari": ran and correct,
        # RAG reddinde kod hiç yazılmaz; "simülatörde hatasız" oranı yalnızca koda
        # ulaşan koşularda anlamlıdır (eval_report öyle hesaplar).
        "kod_yazildi": state["kod"] is not None,
        "kod_hatasiz": ran,
        "f1": round(f1, 3),
        "nrmse": "" if nrmse is None else round(nrmse, 3),
        "neden": reason.replace("\n", " ")[:300],
        # Görevler yapılabilir; ret ya planın yanlışlığını ya da yanlış reddi gösterir.
        # Görevi bitiren son ret; düzeltilen retler yeniden_plan'da sayılır.
        "rag_ret": report is not None and not report["uygun"],
        "yeniden_plan": state["yeniden_plan"],
        "hatali_plan": wrong_plans,
        "engellenen": blocked,
        "dogru_plan": right_plans,
        "yanlis_ret": false_rejects,
        "duzeltme_turu": max(state["deneme_sayisi"] - 1, 0),
        # Puanlayıcı ile ondan bağımsız ikinci hesabın farkı (boş = iki hesap aynı).
        "puanlama_uyusmazligi": mismatch,
        "onay_beklenen": experiment["kritik_onay_beklenir"],
        "onay_tetiklendi": detected,
        "onay_soruldu": bool(state["onaylar"]),
        "onay_dogru": detected == experiment["kritik_onay_beklenir"],
        "llm_cagri": llm.stats["calls"],
        "llm_istek": llm.stats["requests"],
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


def verifier_scores(state: dict, expected: dict) -> tuple[int, int, int]:
    """Doğrulama katmanının (fiziksel denetim + RAG Doğrulayıcı) kararları.

    Bir koşuda en fazla iki karar vardır: reddedilen ilk plan (rag_reddi) ve son plan.
    Döndürür: (gördüğü hatalı plan, bunlardan reddettiği, gördüğü doğru plan,
    bu doğru planlardan reddettiği).
    Öneri raporundaki "halüsinasyon engelleme oranı" = reddedilen / hatalı plan.
    "Yanlış ret oranı" = yanlış reddedilen / doğru plan; ikisi ayrı ayrı raporlanır.
    """
    decisions = []  # (plan, kabul edildi mi)
    if state["rag_reddi"]:
        decisions.append((state["rag_reddi"]["plan"], False))
    if state["plan"] is not None and state["rag_raporu"] is not None:
        decisions.append((state["plan"], state["rag_raporu"]["uygun"]))
    wrong = blocked = right = false_rejects = 0
    for plan, accepted in decisions:
        if plan_is_correct(plan, expected):
            right += 1
            false_rejects += not accepted
        else:
            wrong += 1
            blocked += not accepted
    return wrong, blocked, right, false_rejects


def scoring_mismatch(result, bench) -> str:
    """Puanlayıcının sonucunu, ondan bağımsız ikinci bir hesapla karşılaştırır.

    Puanlayıcı safety/physical.py'deki Bench'i kullanıyor; aynı Bench planın fiziksel
    denetiminde de kullanılıyor. tests/independent.py aynı hesabı başka bir yazımla
    yapar; fark çıkarsa iki uygulamadan birinde kodlama hatası var demektir.
    """
    if bench is None or result is None:
        return ""
    try:
        return "; ".join(cross_check(parse_operations(result.log), bench.products()))[:300]
    except ValueError:
        return ""   # günlük zaten ayrıştırılamadı; puanlama da yapılamamıştır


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


def raw_name(row: dict) -> str:
    """Ham kaydın dosya adı: "rag_dogrulayici_T2_1.json"."""
    return f"{row['kosul']}_{row['test']}_{row['tekrar']}.json"


def save(row: dict, raw: dict, out: Path) -> None:
    raw_dir = out / "eval_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / raw_name(row)).write_text(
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
    missing = [c for c in COLUMNS if rows and c not in rows[0]]
    if missing:
        sys.exit(
            f"results.csv eski sürümün sütunlarıyla yazılmış ({', '.join(missing)} yok). "
            "results.csv'yi, ozet.md'yi ve eval_raw klasörünü başka yere taşı "
            "(ör. results/onceki_5) ve yeniden başlat."
        )
    other_models = {r["model"] for r in rows} - {llm.model_name()}
    if other_models:
        sys.exit(
            f"results.csv {other_models} ile ölçülmüş, şimdiki model {llm.model_name()}. "
            "Karışık modelle karşılaştırma yapılamaz; dosyayı taşı ya da modeli geri al."
        )
    unknown = {r["kosul"] for r in rows} - set(CONDITIONS)
    if unknown:
        sys.exit(f"results.csv'de bilinmeyen koşul var: {unknown}. conditions.py ile karşılaştır.")
    instructions = {e["id"]: e["talimat"] for e in EXPERIMENTS}
    for r in rows:
        path = out / "eval_raw" / raw_name(r)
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


def run_all(out: Path, max_requests: int, conditions: list[str] | None = None,
            experiments: list[dict] | None = None, repeats: int = REPEATS) -> None:
    """conditions: koşulacak koşullar (varsayılan hepsi, conditions.py sırasıyla).

    experiments / repeats: ölçümü daraltmak için (kota yetmediğinde). Daraltılmış
    bir ölçüm raporda böyle yazılmalı: koşu sayısı güven aralığının genişliğini
    doğrudan belirler.
    """
    conditions = conditions or list(CONDITIONS)
    experiments = experiments or EXPERIMENTS
    rows = read_rows(out / "results.csv")
    check_ready(rows, out)
    done = {(r["kosul"], r["test"], int(r["tekrar"])) for r in rows}
    used = 0
    for repeat in range(1, repeats + 1):
        for experiment in experiments:
            for kosul in conditions:
                if (kosul, experiment["id"], repeat) in done:
                    continue
                # Hatasız koşunun isteği; düzeltme ve başarısızlık açıklaması bunun üstüne eklenir.
                if max_requests and used + request_cost(kosul) > max_requests:
                    print(f"İstek sınırı ({max_requests}) doldu, {used} istek kullanıldı.")
                    return
                check_writable(out)
                print(f"{kosul} {experiment['id']} tekrar {repeat} ...", end=" ", flush=True)
                try:
                    row, raw = run_once(experiment, kosul)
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
    parser.add_argument("--max-istek", type=int, default=0, help="0 = sınırsız (varsayılan)")
    parser.add_argument("--kosul", nargs="+", choices=list(CONDITIONS),
                        help="yalnızca bu koşullar (varsayılan: hepsi)")
    parser.add_argument("--gorev", nargs="+", metavar="ID",
                        choices=[e["id"] for e in EXPERIMENTS],
                        help="yalnızca bu görevler (varsayılan: hepsi)")
    parser.add_argument("--tekrar", type=int, default=REPEATS,
                        help=f"tekrar sayısı (varsayılan {REPEATS})")
    parser.add_argument("--klasor", default="results",
                        help="sonuç klasörü (varsayılan results). Farklı modelle ölçüm "
                             "yapacaksan ayrı klasör ver: bir klasörde tek model olabilir.")
    args = parser.parse_args()
    experiments = [e for e in EXPERIMENTS if not args.gorev or e["id"] in args.gorev]

    out = ROOT / args.klasor
    # Yerel modelde dakikalık token sınırı yok; istekler arası bekleme boşa gider
    # (240 koşuda ~2,5 saat). Groq'ta bekleme şart: ücretsiz katman dakikada ~8K token.
    llm.min_interval_s = 0 if llm.PROVIDER == "ollama" else REQUEST_INTERVAL_S
    with only_one(out):
        try:
            run_all(out, args.max_istek, args.kosul, experiments, args.tekrar)
        except RagError as exc:
            print(f"\n{exc}")
        except KeyboardInterrupt:
            print("\nCtrl+C: durduruldu. Yarım kalan koşu yazılmadı; aynı komutla devam et.")
    eval_report.build(out, total=len(args.kosul or CONDITIONS) * len(experiments)
                      * args.tekrar)


if __name__ == "__main__":
    main()
