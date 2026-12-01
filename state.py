"""
state.py - Ajanların paylaştığı ortak "state" (durum) sözlüğü.

LangGraph'taki fikir: ajanlar birbirini çağırmaz. Her biri bu sözlüğü alır,
kendi alanlarını doldurur ve geri verir. Bir deneyin bütün hikâyesi tek yerde
durur; bu yüzden hata ayıklamak ve sonucu raporlamak kolaydır.
"""

import lab_config as lab
from conditions import DEFAULT

# Hangi düğüm hangi alanı yazar? (Diğer alanları yalnızca okur.)
#   planner    -> plan, rag_istegi, hata            (Ana ajan: talimatı anlar, RAG'a görev verir)
#   safety     -> onay_gerekiyor, onay_nedenleri     (kurallar, LLM yok)
#   rag_check  -> plan_icerigi, baglam, rag_raporu   (fiziksel denetim + RAG Doğrulayıcı)
#   manager    -> gorev_onaylandi, yonetici_mesaji   (Ana ajan: Yürütücüye izin)
#                 ret ve hak varsa: rag_reddi, yeniden_plan; planı ve sonrasını sıfırlar
#   approval   -> onaylandi, onaylar (ret: durum)    (insan, yalnızca kritik işlemde)
#   coder      -> kod, baglam (ve eski run_result / hata / run_ihlalleri'ni temizler)
#   supervisor -> run_result, hata, deneme_sayisi, run_ihlalleri
#   reporter   -> sonuc_mesaji                       (Ana ajan: kullanıcıya sonuç)
#   end        -> durum
#   coder + supervisor birlikte Yürütücü ajandır. gecmis'i yalnızca orkestratör yazar.


def new_state(talimat: str, kosul: str = DEFAULT) -> dict:
    """Yeni bir deney için başlangıç durumu.

    kosul: hangi bileşenlerin açık olduğu (conditions.py). Normal kullanımda tam sistem.
    """
    return {
        "talimat": talimat,
        "kosul": kosul,           # karşılaştırma koşulu; düğümler buna göre bileşen atlar
        "plan": None,             # Ana ajanın adım listesi
        "rag_istegi": None,       # Ana ajanın RAG'a görevi: {"soru", "sorgu", "dosyalar"}
        "rag_reddi": None,        # son reddedilen plan ve gerekçe: {"plan", "gerekce"}
        "yeniden_plan": 0,        # RAG reddi yüzünden kaç kez yeniden plan yapıldı
        "plan_icerigi": None,     # planın sonunda kuyular, kodla hesaplanmış (RAG'a verilir)
        "baglam": [],             # RAG'dan gelen doküman parçaları
        "rag_raporu": None,       # None = henüz doğrulanmadı; {"uygun", "gerekce", "varsayimlar", "kaynaklar"}
        "gorev_onaylandi": None,  # Ana ajanın kararı: None = henüz karar yok, True / False
        "yonetici_mesaji": "",    # Ana ajanın Yürütücüye verdiği görev
        "kod": None,              # Yürütücünün son yazdığı protokol
        "run_result": None,       # son çalıştırmanın RunResult'ı
        "hata": None,             # son hata metni (yoksa None)
        "run_ihlalleri": [],      # çalışan kodun güvenlik ihlalleri (planınkilerden ayrı)
        "deneme_sayisi": 0,       # Yürütücünün çalıştırma sayısı
        "max_deneme": lab.MAX_FIX_ATTEMPTS,
        "onay_gerekiyor": None,   # None = kurallar henüz çalışmadı
        "onay_nedenleri": [],     # [{"kural": ..., "aciklama": ...}]
        "onaylandi": None,        # insanın SON cevabı: None = hiç sorulmadı, True / False
        "onaylar": {},            # aşama -> cevap: {"plan": True, "nihai": False}
        "sonuc_mesaji": None,     # Ana ajanın kullanıcıya son mesajı
        "durum": "devam",         # "devam" / "bitti" / "basarisiz" / "iptal"
        "gecmis": [],             # düğüm geçişlerinin kaydı
    }
