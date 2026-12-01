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
from safety.physical import check_plan, describe_contents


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
        # Hesaplanmış kuyu içerikleri de geri verilir: model sözlü gerekçeden çok
        # somut sayılarla planını düzeltebilir (değerlendirmede aynı hesap hatası
        # yalnızca gerekçeyle tekrarlandı).
        _, contents = check_plan(state["plan"])
        state["rag_reddi"] = {
            "plan": state["plan"],
            "gerekce": report["gerekce"],
            "kuyular": describe_contents(contents),
        }
        state["yeniden_plan"] += 1
        state["plan"] = None
        state["rag_istegi"] = None
        state["onay_gerekiyor"] = None
        state["onay_nedenleri"] = []
        state["rag_raporu"] = None
        state["plan_icerigi"] = None
        state["baglam"] = []
        return state

    state["gorev_onaylandi"] = False
    return state


# --------------------------------------------------------------------------
# 3) Sonuç: kullanıcıya ne söylenecek?
# --------------------------------------------------------------------------
def succeeded(state: dict) -> bool:
    result = state["run_result"]
    return (
        result is not None
        and result.success
        and state["hata"] is None
        and state["onaylandi"] is not False  # insan reddettiyse başarı değildir
    )


def fault_source(state: dict) -> str:
    """Başarısızlık kimden kaynaklanıyor? Kullanıcıya doğru öneriyi vermek için.

    "talimat": talimat plana çevrilemedi (anlaşılmadı, boş kuyu istendi ...);
               kullanıcı talimatı açıklaştırarak çözebilir.
    "plan"   : Ana ajanın planı doğrulamadan geçemedi. Talimat yapılamaz olabilir
               (5 µL, kuyuya sığmayan hacim) ya da talimat doğrudur ama sistem
               doğru planı kuramamıştır (seri dilüsyon hesabı). Hangisi olduğu
               gerekçede yazar; açıklamayı yapan LLM buna göre ayırır.
               İlk plan geçerliydi ama reddedildi ve düzeltilmiş plan bozuk geldiyse
               de buraya girer: talimat bir kez plana çevrilebilmişti.
    "sistem" : plan uygundu ama Yürütücü çalışan kod yazamadı; kullanıcının
               düzeltebileceği bir şey yok.
    """
    if state["plan"] is None:
        return "plan" if state.get("rag_reddi") else "talimat"
    if state["gorev_onaylandi"] is False:
        return "plan"
    return "sistem"


def failure_reason(state: dict) -> str:
    """Neden olmadı? LLM'siz, kayıttan çıkarılan kısa ve kesin metin."""
    if state["onaylandi"] is False:
        return "İnsan kritik işlem için onay vermedi."
    if state["plan"] is None:
        rejection = state.get("rag_reddi")
        if rejection:
            # İlk plan reddedildi, düzeltilmiş plan geçerli JSON gelmedi: ret nedeni kaybolmasın.
            return (
                f"RAG doğrulaması planı reddetti: {rejection['gerekce']} "
                f"Düzeltilmiş plan da kurulamadı. {state['hata'] or ''}"
            ).strip()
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
    if state["onaylandi"] is False:
        state["sonuc_mesaji"] = cancel_message(state)
        return state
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
    # log satırlarını saymak yanlış olurdu: transfer() başlığı ve alt satırları ayrı sayılır.
    count = len(result.operations) if result.operations is not None else len(result.log)
    lines = [
        f"İşlem tamamlandı: robot simülatörde {count} işlemi (uç alma, çekme, boşaltma ...) "
        f"hatasız yaptı ({state['deneme_sayisi']}. denemede)."
    ]
    if state["rag_raporu"]["varsayimlar"]:
        lines.append("Talimatta belirtilmediği için şunlar varsayıldı:")
        lines += [f"- {item}" for item in state["rag_raporu"]["varsayimlar"]]
    return "\n".join(lines)


def cancel_message(state: dict) -> str:
    """İnsan onay vermedi. LLM gerekmez: neyin neden sorulduğu kayıtta."""
    reasons = "; ".join(item["aciklama"] for item in state["onay_nedenleri"]) or "kritik işlem"
    if state["kod"] is None:
        done = "Kod yazılmadı, robot hiçbir şey yapmadı."
    else:
        done = "Protokol yalnızca simülatörde denendi; robotta çalıştırılmadı."
    return f"İşlem iptal edildi: şu kritik işlem için onay vermedin: {reasons}. {done}"


def build_system_prompt() -> str:
    # Öneriler gerçek sınırlara dayansın: "10 µL deneyin" ya da "başka pipet seçin"
    # gibi yapılamayacak öneriler verilmesin (yerel denemede görüldü).
    return f"""Sen bir laboratuvar otomasyon sisteminin ana ajanısın. Kullanıcının isteği
yerine getirilemedi. Kullanıcıya bunu Türkçe, kısa (en fazla 4 cümle) ve teknik
olmayan bir dille anlat.

LABORATUVARIN SINIRLARI (öneri verirken bunlara uy, başka seçenek uydurma):
- Tek pipet var: {lab.PIPETTE['name']}, tek seferde {lab.PIPETTE['min_volume_ul']}-\
{lab.PIPETTE['max_volume_ul']} µL. Daha büyük hacim birkaç seferde taşınabilir; daha küçüğü
  hiç çekilemez. Başka pipet yoktur.
- Plaka kuyusu en fazla {lab.PLATE_WELL_MAX_UL} µL, rezervuar gözü en fazla \
{lab.RESERVOIR_WELL_MAX_UL} µL alır.
- Dolu rezervuar gözleri: {", ".join(f"{w} {r['name']}" for w, r in lab.REAGENTS.items())}

Anlatım:
1. "Olmadı" de ve asıl nedeni söyle.
2. Ne yapılabileceğini öner; öneri HATANIN KAYNAĞINA göre değişir:
   - talimat: kullanıcı talimatını nasıl değiştirirse işin yapılabileceğini söyle.
   - plan: önce gerekçeye bak. Talimatın KENDİSİ donanımla yapılamıyorsa (pipetin
     çekebileceğinden az hacim, kuyuya sığmayan hacim, boş kaynak) bunu söyle ve
     yapılabilir bir değer öner. Talimat yapılabilir göründüğü halde sistem doğru
     planı kuramadıysa (hesap ya da adım hatası) sorunun sistemde olduğunu söyle;
     kullanıcıdan talimatı "değiştirmesini" isteme, yalnızca adımları ve hacimleri
     daha açık yazarsa yardımcı olacağını söyleyebilirsin.
   - sistem: sorun sistemin kendi yazdığı koddadır, kullanıcının hatası DEĞİLDİR.
     Bunu açıkça söyle. Kullanıcıdan kod, labware, pipet, uç ya da ayar düzeltmesini
     İSTEME; yalnızca tekrar denemesini ya da talimatı daha basit yazmasını öner.
3. Kendin hacim ya da oran HESAPLAMA ve doğrulama raporundaki sayısal önerileri
   tekrarlama: o sayılar hesaplanmadı, yanlış olabilir (değerlendirmede 1:2 seyreltme
   için 1:3 karışım önerildi). Sayı yalnızca talimattan ya da yukarıdaki sınırlardan
   geliyorsa yazılabilir.
Yalnızca verilen bilgilere dayan; bilmediğin bir şeyi uydurma. Kod yazma."""


def build_user_prompt(state: dict, reason: str) -> str:
    # Düzeltilmiş plan kurulamadıysa reddedilen ilk planı gösteriyoruz.
    steps = state["plan"] or (state.get("rag_reddi") or {}).get("plan") or []
    plan = "\n".join(format_step(step) for step in steps) or "(plan yok)"
    report = state["rag_raporu"]
    report_text = json.dumps(report, ensure_ascii=False) if report else "(doğrulama yapılmadı)"
    return (
        f"KULLANICININ TALİMATI:\n{state['talimat']}\n\nPLAN:\n{plan}\n\n"
        f"RAG DOĞRULAMA RAPORU:\n{report_text}\n\nNEDEN:\n{reason}\n\n"
        f"HATANIN KAYNAĞI: {fault_source(state)}"
    )
