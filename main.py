"""
main.py - Terminal kanalı: talimatı alır, birleşik ajan sistemini çalıştırır.

Çalıştırma (venv açıkken):
    python main.py "Kaba 50 µL sıvı koy"
    python main.py            (talimatı sorar)
    python main.py --kosul klasik_rag "Kaba 50 µL sıvı koy"
                              (karşılaştırma koşuluyla; bkz. conditions.py)
"""

import sys

import llm
import orchestrator
from conditions import CONDITIONS, DEFAULT
from rag.retriever import RagError
from safety.nodes import format_step


def show(state: dict) -> None:
    print("=== TALİMAT ===")
    print(state["talimat"])

    print("\n=== ANA AJANIN PLANI ===")
    for step in state["plan"] or []:
        print(format_step(step))

    request = state["rag_istegi"]
    if request:
        print("\n=== ANA AJANDAN RAG'A ===")
        print("soru    :", request["soru"] or "-")
        print("sorgu   :", request["sorgu"])
        print("dosyalar:", ", ".join(request["dosyalar"]) or "bütün indeks")

    report = state["rag_raporu"]
    if report:
        print("\n=== RAG DOĞRULAMA RAPORU ===")
        print("karar      :", "uygun" if report["uygun"] else "UYGUN DEĞİL")
        print("gerekçe    :", report["gerekce"] or "-")
        print("varsayımlar:", "; ".join(report["varsayimlar"]) or "-")
        print("kaynaklar  :", " ".join(report["kaynaklar"]) or "-")

    # Her denemenin kodu ayrı ayrı: neyin düzeltildiği görülsün.
    attempt = 0
    for item in state["gecmis"]:
        if item["dugum"] == "coder":
            attempt += 1
            print(f"\n=== YÜRÜTÜCÜ: KOD, DENEME {attempt} ===")
            print(item["kod"])

    result = state["run_result"]
    if result and result.success:
        print("=== ROBOT ADIMLARI ===")
        for line in result.log:
            print(line)

    print("\n=== GEÇMİŞ ===")
    for item in state["gecmis"]:
        line = f"{item['sira']:>2}. {item['dugum']}"
        if item["dugum"] == "supervisor":
            line += f" (deneme {item['deneme']}): " + (item["hata"] or "başarılı")
        elif item["dugum"] == "planner" and item["hata"]:
            line += ": " + item["hata"]
        elif item["dugum"] == "planner" and item["rag_istegi"]:
            files = ", ".join(item["rag_istegi"]["dosyalar"]) or "bütün indeks"
            line += f": RAG'a sorgu \"{item['rag_istegi']['sorgu']}\" ({files})"
        elif item["dugum"] == "rag_check":
            line += ": " + ("uygun" if item["rag_uygun"] else "UYGUN DEĞİL")
            line += " - başvuru " + " ".join(item["baglam"])
        elif item["dugum"] == "manager":
            if item["gorev_onaylandi"]:
                line += ": görev onaylandı, Yürütücü başlıyor"
            elif item["gorev_onaylandi"] is None:
                line += ": RAG reddetti, Ana ajan planı gerekçeyle yeniden yapacak"
            else:
                line += ": görev reddedildi"
        elif item["dugum"] == "safety":
            line += ": " + ("; ".join(item["onay_nedenleri"]) or "kritik işlem yok")
        elif item["dugum"] == "approval":
            answer = "ONAY" if item["onaylandi"] else "RET"
            line += f": insan {answer} ({'; '.join(item['onay_nedenleri'])})"
        elif item["dugum"] == "end":
            line += f": {item['durum']}"
        print(line)

    print("\n=== ÖZET ===")
    print("koşul        :", CONDITIONS[state["kosul"]]["ad"])
    print("durum        :", state["durum"])
    print("deneme sayısı:", state["deneme_sayisi"], "/", state["max_deneme"])
    print("son hata     :", state["hata"])
    print("insan onayı  :", state["onaylar"] or "istenmedi")
    print("LLM          :", llm.stats)

    if state["sonuc_mesaji"]:
        print("\n=== ANA AJAN ===")
        print(state["sonuc_mesaji"])


def main() -> int:
    # Windows'ta çıktı bir dosyaya yönlendirilirse Türkçe karakterler bozulmasın.
    sys.stdout.reconfigure(encoding="utf-8")

    args = sys.argv[1:]
    kosul = DEFAULT
    if args[:1] == ["--kosul"]:
        if len(args) < 2 or args[1] not in CONDITIONS:
            print(f"--kosul şunlardan biri olmalı: {', '.join(CONDITIONS)}")
            return 1
        kosul, args = args[1], args[2:]
    # "--yardim" gibi bir seçenek talimat sanılmasın: --kosul dışında seçenek yok.
    unknown = [a for a in args if a.startswith("--")]
    if unknown:
        print(f"Bilinmeyen seçenek: {unknown}. Kullanım: python main.py [--kosul ad] \"talimat\"")
        return 1
    try:
        talimat = " ".join(args) or input("Talimat: ")
    except (EOFError, KeyboardInterrupt):
        talimat = ""
    if not talimat.strip():
        print("Talimat boş olamaz.")
        return 1

    try:
        state = orchestrator.run(talimat, kosul=kosul)
    except llm.LLMError as exc:
        show(exc.state)  # nereye kadar gelindiği görülsün
        print("\nModelden cevap alınamadı:", exc)
        return 2
    except RagError as exc:
        print(exc)
        return 4
    except KeyboardInterrupt:
        print("\nCtrl+C: durduruldu, deney tamamlanmadı.")
        return 130

    show(state)
    if state["durum"] == "iptal":
        return 3
    return 0 if state["durum"] == "bitti" else 1


if __name__ == "__main__":
    # Çıkış kodu: 0 = başarılı, 1 = başarısız, 2 = LLM'e ulaşılamadı, 3 = insan reddetti,
    # 4 = RAG indeksi yok, 130 = Ctrl+C ile durduruldu
    sys.exit(main())
