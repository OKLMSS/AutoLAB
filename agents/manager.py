"""
agents/manager.py - Ana ajan: görevi yönetir, sonucu kullanıcıya bildirir.

Ana ajanın üç işi var:
  1. Talimatı anlamak, plana çevirmek ve RAG'a ne arayacağını söylemek
                                           -> agents/planner.py (LLM)
  2. RAG raporuna göre karar vermek        -> decision_node (bu adım LLM ÇAĞIRMAZ)
     uygun     : Yürütücüye "görev onaylandı, başla"
     uygun değil, hak var : plan, ret gerekçesiyle 1'e geri döner; planı
                 LLM gerekçeyi okuyarak düzeltir (lab_config.MAX_REPLANS)
     uygun değil, hak yok : 3'e geçilir
  3. Sonucu kullanıcıya bildirmek          -> report_node
     Başarılıysa özet hazır şablondan yazılır (LLM YOK).
     Başarısızsa LLM, kullanıcıya "olmadı, şu sebeple" diye açıklar.

Karar (2) bilerek bir LLM çağrısına bağlanmadı: raporun "uygun" alanı zaten
bir LLM'in (RAG Doğrulayıcının) kararıdır; ikinci bir LLM'e aynı şeyi sormak
kota harcar ve aynı rapora farklı kararlar verebilir. Rapora LLM ile tepki
verilen yer, retten sonraki yeniden planlamadır (1).
"""

import json

import lab_config as lab
from llm import LLMError, ask
from safety.nodes import format_step


# --------------------------------------------------------------------------
# 2) Karar: Yürütücü başlasın mı?
# --------------------------------------------------------------------------
def decision_node(state: dict) -> dict:
    """Düğüm: rag_raporu -> gorev_onaylandi, yonetici_mesaji (ya da yeniden plan)."""
    report = state["rag_raporu"]
    if report["uygun"]:
        state["gorev_onaylandi"] = True
        lines = ["Görev onaylandı, başlayabilirsin. Planı aynen uygula."]
        if report["varsayimlar"]:
            lines.append("Doğrulanan varsayımlar:")
            lines += [f"- {item}" for item in report["varsayimlar"]]
        state["yonetici_mesaji"] = "\n".join(lines)
        return state

    if state["yeniden_plan"] < lab.MAX_REPLANS:
        # RAG yanılmış olabilir, plan da yanlış olabilir: Ana ajan gerekçeyi okuyup
        # planı yeniden yapsın. Plan ve ona bağlı her şey sıfırlanır; route()
        # boş planı görünce planner'a gider.
        state["rag_reddi"] = {"plan": state["plan"], "gerekce": report["gerekce"]}
        state["yeniden_plan"] += 1
        state["plan"] = None
        state["rag_istegi"] = None
        state["onay_gerekiyor"] = None
        state["onay_nedenleri"] = []
        state["rag_raporu"] = None
        state["baglam"] = []
        return state

    state["gorev_onaylandi"] = False
    return state


# --------------------------------------------------------------------------
# 3) Sonuç: kullanıcıya ne söylenecek?
# --------------------------------------------------------------------------
def succeeded(state: dict) -> bool:
    result = state["run_result"]
    return result is not None and result.success and state["hata"] is None


def failure_reason(state: dict) -> str:
    """Neden olmadı? LLM'siz, kayıttan çıkarılan kısa ve kesin metin."""
    if state["plan"] is None:
        return f"Talimat plana çevrilemedi. {state['hata'] or ''}".strip()
    if state["gorev_onaylandi"] is False:
        again = " (plan bir kez düzeltildi, yine reddedildi)" if state["yeniden_plan"] else ""
        return f"RAG doğrulaması görevi reddetti{again}: {state['rag_raporu']['gerekce']}"
    if state["hata"] is not None:
        return (
            f"Yürütücü {state['deneme_sayisi']} denemede başaramadı. "
            f"Son hata: {state['hata']}"
        )
    return "Görev tamamlanmadı."


def report_node(state: dict) -> dict:
    """Düğüm: bütün state -> sonuc_mesaji."""
    if succeeded(state):
        state["sonuc_mesaji"] = success_message(state)
        return state

    reason = failure_reason(state)
    try:
        state["sonuc_mesaji"] = ask(build_system_prompt(), build_user_prompt(state, reason))
    except LLMError:
        # Kullanıcı nedeni her durumda öğrenmeli; açıklayamıyorsak kaydı aynen veririz.
        state["sonuc_mesaji"] = f"İşlem yapılamadı. {reason}"
    return state


def success_message(state: dict) -> str:
    result = state["run_result"]
    lines = [
        f"İşlem tamamlandı: robot simülatörde {len(result.log)} adımı hatasız yaptı "
        f"({state['deneme_sayisi']}. denemede)."
    ]
    if state["rag_raporu"]["varsayimlar"]:
        lines.append("Talimatta belirtilmediği için şunlar varsayıldı:")
        lines += [f"- {item}" for item in state["rag_raporu"]["varsayimlar"]]
    return "\n".join(lines)


def build_system_prompt() -> str:
    return """Sen bir laboratuvar otomasyon sisteminin ana ajanısın. Kullanıcının isteği
yerine getirilemedi. Kullanıcıya bunu Türkçe, kısa (en fazla 4 cümle) ve teknik
olmayan bir dille anlat:
1. "Olmadı" de ve asıl nedeni söyle.
2. Kullanıcı talimatını nasıl değiştirirse işin yapılabileceğini öner.
Yalnızca verilen bilgilere dayan; bilmediğin bir şeyi uydurma. Kod yazma."""


def build_user_prompt(state: dict, reason: str) -> str:
    plan = "\n".join(format_step(step) for step in state["plan"] or []) or "(plan yok)"
    report = state["rag_raporu"]
    report_text = json.dumps(report, ensure_ascii=False) if report else "(doğrulama yapılmadı)"
    return (
        f"KULLANICININ TALİMATI:\n{state['talimat']}\n\nPLAN:\n{plan}\n\n"
        f"RAG DOĞRULAMA RAPORU:\n{report_text}\n\nNEDEN:\n{reason}"
    )
