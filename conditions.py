"""
conditions.py - Karşılaştırma koşulları: AYNI sistemin bileşenleri açılıp kapanır.

Sistem tektir (Ana ajan -> RAG Doğrulayıcı -> Yürütücü). Değerlendirmede, her
bileşenin katkısını görmek için bileşenler sırayla eklenir (ablasyon). Her koşul
bir öncekine TEK bir bileşen ekler; bu yüzden iki komşu koşulun farkı o bileşenin
katkısıdır:

    K1 yalniz_llm       : dil modeli tek başına (doküman yok, plan denetlenmez)
    K2 klasik_rag       : + Yürütücüye Opentrons dokümanları (klasik RAG)
    K3 rag_fiziksel     : + planın kodla fiziksel denetimi (taşma, boş kuyu, alt sınır)
    K4 rag_dogrulayici  : + RAG Doğrulayıcı ajan (LLM, dokümana ve talimata göre) = tam sistem

Bütün koşullarda aynı kalanlar (kontrol değişkenleri): Planlayıcı istemi, test
seti, model, güvenlik kuralları ve insan onayı, Yürütücünün simülatörde öz-düzeltmesi.

Gelecekte Hyper-RAG ya da MEGA-RAG eklenirse yeni bir koşul olarak buraya yazılır
ve K4 ile karşılaştırılır; sistemin geri kalanı değişmez.
"""

CONDITIONS = {
    "yalniz_llm": {
        "ad": "K1 Yalnız LLM",
        "rag": False, "fiziksel": False, "dogrulayici": False,
    },
    "klasik_rag": {
        "ad": "K2 Klasik RAG",
        "rag": True, "fiziksel": False, "dogrulayici": False,
    },
    "rag_fiziksel": {
        "ad": "K3 RAG + fiziksel denetim",
        "rag": True, "fiziksel": True, "dogrulayici": False,
    },
    "rag_dogrulayici": {
        "ad": "K4 RAG + Doğrulayıcı ajan (tam sistem)",
        "rag": True, "fiziksel": True, "dogrulayici": True,
    },
}

# main.py ve normal kullanım tam sistemle çalışır; diğerleri yalnızca ölçüm içindir.
DEFAULT = "rag_dogrulayici"


def components(name: str) -> dict:
    """Koşulun açık bileşenleri. Bilinmeyen adda ValueError (yazım hatası sessiz geçmesin)."""
    if name not in CONDITIONS:
        raise ValueError(f"Bilinmeyen koşul: {name!r}. Seçenekler: {', '.join(CONDITIONS)}")
    return CONDITIONS[name]


def request_cost(name: str) -> int:
    """Hatasız bir koşunun LLM isteği: plan + kod, Doğrulayıcı açıksa +1."""
    return 2 + components(name)["dogrulayici"]
