"""
agents/rag_checker.py - RAG Doğrulayıcı: görevi, kod yazılmadan ÖNCE doğrular.

Ana ajan ona ne arayacağını söyler (state["rag_istegi"]): neyi doğrulasın, hangi
İngilizce metinle ve hangi doküman dosyalarında arasın. Ana ajan istek
yazmadıysa sorgu plandan sabit kurallarla kurulur ve bütün indekste aranır.

Bulduğu parçalarla planı üç kaynağa göre inceler ve Ana ajana bir rapor verir:
  1. Kullanıcının talimatı: plan istenen şeyi mi yapıyor?
  2. Lab verisi (lab_config): kuyular, reaktifler, kapasiteler, pipet sınırları
  3. Opentrons dokümanları (RAG): bu işlem bu donanımla yapılabilir mi?

Talimat belirsizse ("kaba 50 µL sıvı koy": hangi kap, hangi sıvı?) planın
yaptığı seçimleri "varsayimlar" alanında açıkça yazar; böylece kullanıcı
neyin varsayıldığını görür.

DİKKAT: Karar LLM'indir, yanılabilir. Bu yüzden güvenlik kapısı DEĞİLDİR:
güvenlik kuralları (safety/rules.py) ve insan onayı ondan bağımsız çalışır.
"""

import json

import lab_config as lab
from llm import ask
from rag.retriever import build_query, search


def rag_check_node(state: dict) -> dict:
    """Düğüm: plan + talimat + Ana ajanın isteği + doküman parçaları -> rag_raporu (ve baglam)."""
    request = state["rag_istegi"]
    if request:
        state["baglam"] = search(request["sorgu"], dosyalar=request["dosyalar"] or None)
    else:
        state["baglam"] = search(build_query(state["plan"]))
    # Bulunan parçalar Yürütücüye de verilir: aynı aramayı iki kez yapmayalım.
    sources = [chunk.split("\n")[0] for chunk in state["baglam"]]  # "[dosya.txt]"
    answer = ask(build_system_prompt(), build_user_prompt(state))
    try:
        ok, reason, assumptions = parse_report(answer)
    except ValueError as exc:
        # Rapor okunamadı: görevi suçsuz yere durdurmayalım; asıl hakem simülatör.
        # Ama sessizce geçmesin: raporda ve geçmişte görünür.
        ok, reason, assumptions = True, f"RAG raporu okunamadı ({exc})", []
    state["rag_raporu"] = {
        "uygun": ok,
        "gerekce": reason,
        "varsayimlar": assumptions,
        "kaynaklar": sources,
    }
    return state


def parse_report(answer: str) -> tuple[bool, str, list[str]]:
    """Cevaptaki JSON'u okur: {"uygun": true/false, "gerekce": "...", "varsayimlar": [...]}"""
    start, end = answer.find("{"), answer.rfind("}")
    if start == -1 or end < start:
        raise ValueError("JSON yok")
    try:
        report = json.loads(answer[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON okunamadı: {exc}") from exc
    # "uygun": "false" (metin) Python'da doğru sayılırdı; yalnızca gerçek bool kabul.
    if not isinstance(report.get("uygun"), bool):
        raise ValueError('"uygun" alanı true/false değil')
    assumptions = report.get("varsayimlar") or []
    if not isinstance(assumptions, list):
        assumptions = [assumptions]
    return report["uygun"], str(report.get("gerekce") or ""), [str(a) for a in assumptions]


def build_system_prompt() -> str:
    # Reaktif etiketleri bilerek yok: tehlikeli/pahalı kararı safety/rules.py'nin işi.
    reagents = "\n".join(
        f"  reservoir {well}: {reagent['name']}" for well, reagent in lab.REAGENTS.items()
    )
    return f"""Sen bir laboratuvar sisteminin doğrulayıcısısın. Ana ajan kullanıcının
talimatını bir plana çevirdi. Planı robot çalıştırmadan ÖNCE incele ve Ana ajana rapor ver.
Planı yeniden yazma; yalnızca GERÇEK bir sorun varsa reddet.

LAB VERİSİ:
- Pipet: {lab.PIPETTE['name']}, tek seferde {lab.PIPETTE['min_volume_ul']}-{lab.PIPETTE['max_volume_ul']} µL
- plate: 96 kuyu (A1-H12), kuyu başına en fazla {lab.PLATE_WELL_MAX_UL} µL, başlangıçta BOŞ
- reservoir: 12 göz (A1-A12), göz başına en fazla {lab.RESERVOIR_WELL_MAX_UL} µL
  dolu gözler (diğerleri boş):
{reagents}
- 96 uç

REDDET:
1. Plan talimatla çelişiyor: yanlış kuyu, reaktif ya da hacim; eksik ya da fazla adım.
2. Bir kuyuda biriken toplam hacim kuyu sınırını aşıyor.
3. Boş bir kuyudan ya da gözden çekiliyor (plakada daha önce doldurulmamış kuyu dahil).
4. Bir adımın hacmi pipetin alt sınırının altında.
5. Dokümana göre bu işlem bu donanımla yapılamaz.

REDDETME:
- Talimatta belirtilmeyen ayrıntılar için planın makul seçimleri ("kap" için bir plaka
  kuyusu, "sıvı" için su gibi). Bunları "varsayimlar" listesine yaz.
- Hacmin pipetin ÜST sınırını aşması: robot bunu birkaç seferde taşır.
- Tehlikeli ya da pahalı reaktif: o karar ayrı güvenlik kurallarınındır.

Kuyulardaki hacimleri adım adım topla, sonra karar ver.

ÇIKTI: yalnızca bir JSON nesnesi:
{{"uygun": true ya da false,
  "gerekce": "ret ise hangi adım, neden ve nasıl düzeltilebilir; uygunsa kısa özet",
  "varsayimlar": ["talimatta olmayıp planın seçtiği her ayrıntı, kısa"]}}"""


def build_user_prompt(state: dict) -> str:
    plan = json.dumps(state["plan"], ensure_ascii=False)
    docs = "\n\n---\n\n".join(state["baglam"])
    question = ""
    if state["rag_istegi"] and state["rag_istegi"]["soru"]:
        question = f"\n\nANA AJANIN SORUSU (özellikle bunu doğrula):\n{state['rag_istegi']['soru']}"
    return (
        f"TALİMAT:\n{state['talimat']}\n\nPLAN:\n{plan}{question}\n\n"
        f"DOKÜMAN PARÇALARI:\n{docs}"
    )
