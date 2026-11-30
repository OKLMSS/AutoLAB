"""
safety/nodes.py - Güvenlik ve insan onayı düğümleri.

İnsan onayı YALNIZCA kritik işlemde istenir (tehlikeli/pahalı reaktif, hacim,
uç ya da sıcaklık sınırı). Sıradan görevlerde Ana ajanın kararı yeterlidir.

Onaylayan (approver) bir fonksiyondur: approver(state, asama, nedenler) -> bool
Terminalde insana soran terminal_approver yerine başka bir fonksiyon
verilebilir (değerlendirmede auto_approver). approval_node cevabın nereden
geldiğini bilmez.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Callable

import lab_config as lab
from safety import rules

LOG_PATH = Path(__file__).parent.parent / "results" / "approvals.log"

# Onayın istenebileceği iki aşama
STAGE_PLAN = "plan"     # kritik plan, Yürütücü başlamadan önce
STAGE_FINAL = "nihai"   # kod onaylanmamış kritik bir şey yaptı (ya da gerçek robot ayarı)

Approver = Callable[[dict, str, list[dict]], bool]


def safety_node(state: dict) -> dict:
    """Düğüm: plan -> onay_gerekiyor, onay_nedenleri (LLM yok)."""
    state["onay_nedenleri"] = rules.check(state["plan"], lab, state["talimat"])
    state["onay_gerekiyor"] = len(state["onay_nedenleri"]) > 0
    return state


def approval_node(state: dict, approver: Approver) -> dict:
    """Düğüm: onaylayana sorar, cevabı state'e ve log dosyasına yazar."""
    stage = current_stage(state)
    reasons = reasons_for(state, stage)
    approved = approver(state, stage, reasons)

    # Önce log: kayıt yazılamazsa hata fırlar ve deney devam etmez.
    # partial gibi adı olmayan fonksiyonlarda __name__ yoktur; onun yerine metnini yaz.
    write_log(state, stage, reasons, approved, getattr(approver, "__name__", repr(approver)))

    state["onay_nedenleri"] = reasons
    state["onaylandi"] = approved
    state["onaylar"][stage] = approved
    # Ret: orkestratör Ana ajanın sonuç adımına gider; kullanıcıya iptal bildirilir.
    return state


def current_stage(state: dict) -> str:
    """Onayın hangi aşama için istendiğini state'ten çıkarır."""
    return STAGE_PLAN if state["kod"] is None else STAGE_FINAL


def reasons_for(state: dict, stage: str) -> list[dict]:
    """Bu aşamada gösterilecek nedenler (plandaki ihlaller her zaman hatırlatılır)."""
    reasons = rules.check(state["plan"], lab, state.get("talimat", ""))
    if stage == STAGE_FINAL:
        reasons += state["run_ihlalleri"]
        if lab.FINAL_RUN_REQUIRES_APPROVAL:
            reasons.append(rules.violation("nihai_calistirma", "protokolün nihai çalıştırılması"))
    return reasons


# --------------------------------------------------------------------------
# Onaylayanlar
# --------------------------------------------------------------------------
def terminal_approver(state: dict, stage: str, reasons: list[dict]) -> bool:
    """İnsana terminalde sorar. Yalnızca açık bir "e" onay sayılır."""
    print(f"\n!!! İNSAN ONAYI GEREKİYOR (aşama: {stage}) !!!")
    print("Nedenler:")
    for reason in reasons:
        print("  -", reason["aciklama"])
    print("Plan:")
    for step in state["plan"]:
        print("  " + format_step(step))
    report = state.get("rag_raporu")
    if report:
        print("RAG doğrulaması:", "uygun" if report["uygun"] else "UYGUN DEĞİL", report["gerekce"])
    if stage == STAGE_FINAL:
        # Plan ile kod farklı olabilir; insan gerçekte yapılacakları görmeli.
        print("Robotun yapacağı işlemler (simülasyondan):")
        for line in state["run_result"].log:
            print("  " + line)

    while True:
        try:
            answer = input("Onaylıyor musun? (e/h): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            # Cevap verecek kimse yok ya da Ctrl+C: emin değilsek DURURUZ.
            print("\nCevap alınamadı, ret sayıldı.")
            return False
        if answer == "e":
            return True
        if answer == "h":
            return False
        print('Lütfen "e" ya da "h" yaz.')


def auto_approver(state: dict, stage: str, reasons: list[dict]) -> bool:
    """Her şeyi onaylar. YALNIZCA simülatördeki değerlendirme ve gösterim için."""
    return True


# --------------------------------------------------------------------------
# Yardımcılar
# --------------------------------------------------------------------------
def format_step(step: dict) -> str:
    text = (
        f"{step['adim']:>3}. {step['islem']}: {step['kaynak']} -> {step['hedef']}, "
        f"{step['hacim_ul']} µL ({step['reaktif']})"
    )
    if step.get("sicaklik_c") is not None:
        text += f", {step['sicaklik_c']} °C"
    return text


def write_log(
    state: dict, stage: str, reasons: list[dict], approved: bool, approver_name: str
) -> None:
    """Kararı log dosyasına ekler. Her satır bir JSON nesnesidir."""
    entry = {
        "zaman": datetime.now().astimezone().isoformat(timespec="seconds"),
        "asama": stage,
        "karar": "onay" if approved else "ret",
        "onaylayan": approver_name,  # insan mı, otomatik mi ayırt edilsin
        "nedenler": [reason["aciklama"] for reason in reasons],
        "talimat": state["talimat"],
    }
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    # "a" = append: eski kayıtlar silinmez, sona eklenir.
    with LOG_PATH.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")
