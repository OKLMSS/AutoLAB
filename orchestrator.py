"""
orchestrator.py - Ajanların akışını yöneten orkestratör (LangGraph tarzı).

Tek bir birleşik sistem: LLM + RAG + ajanlar birlikte çalışır.

    Kullanıcı
       │ talimat ("kaba 50 µL sıvı koy")
       ▼
    ANA AJAN ─ planner ──── talimatı plana çevirir, RAG'a ne arayacağını
       │                    (soru, sorgu, dosyalar) söyler (LLM)
       │       safety ───── kritik işlem var mı? (kurallar, LLM yok)
       ▼
    RAG DOĞRULAYICI ─ rag_check ─ Ana ajanın seçtiği dosyalarda arar; planı
       │                          talimata, lab verisine ve dokümana göre
       │                          doğrular, Ana ajana rapor verir (LLM + RAG)
       ▼
    ANA AJAN ─ manager ─── rapor uygunsa "görev onaylandı, başla" (LLM yok)
       │                   değilse gerekçeyle planner'a (bir kez), sonra reporter'a
       │       [approval] ─ yalnızca kritik planda insana sorulur
       ▼
    YÜRÜTÜCÜ ─ coder ──── kodu yazar (LLM)
       │       supervisor ─ simülatörde çalıştırır (LLM yok)
       │         └─ hata: coder'a geri döner, en fazla MAX_FIX_ATTEMPTS deneme
       │       [approval] ─ çalışan kod kritik bir şey yaptıysa insana sorulur
       ▼
    ANA AJAN ─ reporter ── kullanıcıya sonucu bildirir; olmadıysa nedenini
                           açıklar (yalnızca başarısızlıkta LLM)

Sıradaki düğüme YALNIZCA route() karar verir. Bu karar LLM'e bırakılmaz:
aynı state her zaman aynı yola gider.
"""

from functools import partial
from typing import Callable

import lab_config as lab
from conditions import DEFAULT, components
from agents.coder import coder_node
from agents.manager import decision_node, report_node, succeeded
from agents.planner import planner_node
from agents.rag_checker import rag_check_node
from agents.supervisor import supervisor_node
from hal.opentrons_adapter import OpentronsSimulator
from llm import LLMError
from rag.retriever import RagError
from safety.nodes import (
    STAGE_FINAL,
    STAGE_PLAN,
    Approver,
    approval_node,
    safety_node,
    terminal_approver,
)
from state import new_state

# İzleyici: her düğümden ÖNCE izleyici(state, sıradaki düğümün adı) diye çağrılır.
Observer = Callable[[dict, str], None]


def end_node(state: dict) -> dict:
    """Son düğüm: deneyin nasıl bittiğini yazar."""
    if state["onaylandi"] is False:
        state["durum"] = "iptal"
    else:
        state["durum"] = "bitti" if succeeded(state) else "basarisiz"
    return state


# Düğüm adı -> fonksiyon. partial(f, device=X): f'in device parametresi X ile
# doldurulmuş hali; böylece her düğüm tek parametreyle, f(state) diye çağrılır.
# Cihazı değiştirmek için yalnızca o satır değişir.
# approval burada yok: onaylayan her run() çağrısında seçildiği için orada eklenir.
NODES = {
    "planner": planner_node,
    "safety": safety_node,
    "rag_check": rag_check_node,
    "manager": decision_node,
    "coder": coder_node,
    "supervisor": partial(supervisor_node, device=OpentronsSimulator()),
    "reporter": report_node,
    "end": end_node,
}


def route(state: dict) -> str:
    """State'e bakıp sıradaki düğümün adını verir. State'i DEĞİŞTİRMEZ."""
    if state["sonuc_mesaji"] is not None:
        return "end"         # Ana ajan kullanıcıya bildirdi
    if state["onaylandi"] is False:
        return "reporter"    # insan reddetti: hiçbir şey çalıştırılmaz, iptal bildirilir
    if state["plan"] is None:
        # Planner hata yazıp planı boş bıraktıysa talimat anlaşılamamıştır.
        return "reporter" if state["hata"] is not None else "planner"
    if state["onay_gerekiyor"] is None:
        return "safety"      # kurallar henüz çalışmadı
    if state["rag_raporu"] is None:
        return "rag_check"
    if state["gorev_onaylandi"] is None:
        return "manager"
    if not state["gorev_onaylandi"]:
        return "reporter"    # RAG uygun bulmadı: Yürütücü hiç başlamaz
    if state["kod"] is None:
        if state["onay_gerekiyor"] and STAGE_PLAN not in state["onaylar"]:
            return "approval"
        return "coder"
    if state["hata"] is not None:
        if state["deneme_sayisi"] < state["max_deneme"]:
            return "coder"   # öz-düzeltme
        return "reporter"    # denemeler bitti: Ana ajan kullanıcıya nedenini söyler
    if state["run_result"] is None:
        return "supervisor"  # kod var ama henüz çalıştırılmadı
    # Kod, insanın planda onaylamadığı kritik bir şey yaptıysa insan görmeli.
    # Gerçek robotta (FINAL_RUN_REQUIRES_APPROVAL) her çalıştırma sorulur.
    needs_approval = lab.FINAL_RUN_REQUIRES_APPROVAL or unapproved_run_violations(state)
    if needs_approval and STAGE_FINAL not in state["onaylar"]:
        return "approval"
    return "reporter"


def unapproved_run_violations(state: dict) -> list[dict]:
    """Çalışan kodun ihlallerinden, insanın plan aşamasında onaylamadıkları.

    Plan "asit" dedi ve insan onayladıysa, kodun asidi kullanması yeniden sorulmaz.
    Plan "su" deyip kod asit kullandıysa, ya da plan asit deyip kod başka bir
    tehlikeli reaktif kullandıysa sorulur. Karşılaştırma (kural, yer) çiftiyledir.
    """
    approved = set()
    if state["onaylar"].get(STAGE_PLAN):
        # Plan onaylanana kadar onay_nedenleri = planın ihlalleri (safety_node yazar).
        approved = {(v["kural"], v["yer"]) for v in state["onay_nedenleri"]}
    return [v for v in state["run_ihlalleri"] if (v["kural"], v["yer"]) not in approved]


def run(
    talimat: str,
    approver: Approver = terminal_approver,
    kosul: str = DEFAULT,
    observer: Observer | None = None,
) -> dict:
    """Talimatı baştan sona işler, son state'i döndürür.

    approver: onay sorusunu cevaplayan fonksiyon (varsayılan: terminaldeki insan).
    kosul: karşılaştırma koşulu (conditions.py); varsayılan tam sistem. Akış (route)
           bütün koşullarda aynıdır; kapalı bileşeni düğümün kendisi atlar.
    observer: verilirse her düğümden önce observer(state, düğüm adı) çağrılır. Web
              arayüzü ilerlemeyi böyle gösterir; observer hata fırlatırsa akış o düğüm
              başlamadan durur (arayüzdeki "Durdur"). Akışı DEĞİŞTİRMEZ, yalnızca izler.
    """
    components(kosul)  # bilinmeyen koşulda hiçbir şey yapmadan dur
    nodes = {**NODES, "approval": partial(approval_node, approver=approver)}
    state = new_state(talimat, kosul)
    while state["durum"] == "devam":
        name = route(state)
        if observer is not None:
            observer(state, name)
        try:
            state = nodes[name](state)
        except (LLMError, RagError) as exc:
            exc.state = state  # o ana kadarki geçmiş kaybolmasın, çağıran isterse okusun
            raise
        record(state, name)
    return state


def record(state: dict, name: str) -> None:
    """Düğüm bittikten sonraki durumun özetini geçmişe ekler."""
    report = state["rag_raporu"]
    state["gecmis"].append(
        {
            "sira": len(state["gecmis"]) + 1,
            "dugum": name,
            "deneme": state["deneme_sayisi"],
            "hata": state["hata"],
            "kod": state["kod"],
            "baglam": [chunk.split("\n")[0] for chunk in state["baglam"]],  # kaynak adları
            "rag_istegi": state["rag_istegi"],
            "yeniden_plan": state["yeniden_plan"],
            "rag_uygun": report["uygun"] if report else None,
            "rag_gerekce": report["gerekce"] if report else "",
            "gorev_onaylandi": state["gorev_onaylandi"],
            "onaylandi": state["onaylandi"],
            "onay_nedenleri": [x["aciklama"] for x in state["onay_nedenleri"]],
            "durum": state["durum"],
        }
    )
