"""
agents/planner.py - Ana ajanın ilk işi: talimat -> plan + RAG'a ne sorulacağı.

Tek LLM çağrısında iki şey yazılır:
  plan       -> adım adım ne yapılacak
  rag_istegi -> RAG Doğrulayıcıya görev: neyi doğrulasın, hangi İngilizce
                metinle, hangi doküman dosyalarında arasın (rag.retriever.DOCS)

Planlayıcı NE yapılacağını yazar, NASIL yapılacağını değil. Pipet sınırını
bilerek bilmez: 500 µL'yi pipete göre bölmek Yürütücünün işidir. Cihaz
değişirse plan aynı kalır.

RAG Doğrulayıcı planı reddederse buraya gerekçeyle geri dönülür
(state["rag_reddi"]) ve Ana ajan planı düzeltir.
"""

import json
import math
import re

import lab_config as lab
from llm import ask
from rag.retriever import DOCS

MAX_PLAN_ATTEMPTS = 2  # ilk plan geçersizse bir kez düzeltme istenir

PLAN_KEYS = ["adim", "islem", "kaynak", "hedef", "hacim_ul", "reaktif"]
OPERATIONS = ["aktar", "karistir", "at"]
WASTE = "atik"

# Konum biçimi: "reservoir A1" veya "plate B12"
PLATE_PATTERN = re.compile(r"plate [A-H](?:[1-9]|1[0-2])")
RESERVOIR_PATTERN = re.compile(r"reservoir A(?:[1-9]|1[0-2])")


def planner_node(state: dict) -> dict:
    """Düğüm: talimat (+ RAG reddi) -> plan, rag_istegi.

    Geçerli plan çıkmazsa plan None, hata dolu kalır ve orkestratör doğrudan
    Ana ajanın sonuç raporuna geçer."""
    task = f"TALİMAT:\n{state['talimat']}"
    rejection = state.get("rag_reddi")
    if rejection:
        # Model önceki planını hatırlamaz; planı ve ret gerekçesini birlikte veriyoruz.
        task += (
            f"\n\nÖNCEKİ PLANIN:\n{json.dumps(rejection['plan'], ensure_ascii=False)}\n\n"
            f"ÖNCEKİ PLANININ SONUNDA KUYULAR (kodla hesaplandı):\n"
            f"{rejection.get('kuyular') or '(hesaplanmadı)'}\n\n"
            f"RAG DOĞRULAYICI BU PLANI REDDETTİ:\n{rejection['gerekce']}\n\n"
            "Gerekçe haklıysa planı düzelt. Hesaplanan sayıları talimatın istediğiyle "
            "karşılaştır; aynı hatayı tekrarlama. Talimatın istediğini değiştirme.\n"
            # Değerlendirmede (T2) Doğrulayıcı yanlış bir düzeltme hacmi önerdi, Ana ajan
            # da onu kopyaladı. Doğru sayılar talimattan ve kodla yapılan hesaptan gelir.
            "Gerekçede yeni bir hacim ya da oran önerilmişse ona GÜVENME: o sayılar "
            "hesaplanmadı, yanlış olabilir. Hacimleri talimattan ve kurallardan kendin hesapla."
        )
    user = task
    for _ in range(MAX_PLAN_ATTEMPTS):
        answer = ask(build_system_prompt(), user)
        try:
            state["plan"], state["rag_istegi"] = parse_answer(answer)
            state["hata"] = None
            return state
        except ValueError as exc:
            state["hata"] = f"Geçersiz plan: {exc}"
            # Model önceki cevabını hatırlamaz; cevabı da hatayla geri veriyoruz.
            user = (
                f"{task}\n\nÖNCEKİ CEVABIN:\n{answer}\n\n"
                f"SORUN: {exc}\nDüzeltilmiş cevabın TAMAMINI yaz."
            )
    return state


def parse_answer(answer: str) -> tuple[list[dict], dict | None]:
    """Cevaptaki JSON'u okur: (plan, rag_istegi). Plan geçersizse ValueError.

    Beklenen: {"plan": [...], "rag_istegi": {...}}. Yalnızca liste gelirse de
    plan kabul edilir; o zaman RAG sorgusu plandan kurallarla kurulur.
    """
    # Model JSON'un çevresine açıklama ya da ``` koyabilir. Hangisi önce
    # açılıyorsa (nesne mi liste mi) onun ilk ve son ayracı arası alınır.
    brace, bracket = answer.find("{"), answer.find("[")
    is_object = brace != -1 and (bracket == -1 or brace < bracket)
    opening, closing = ("{", "}") if is_object else ("[", "]")
    start, end = answer.find(opening), answer.rfind(closing)
    if start == -1 or end < start:
        raise ValueError("cevapta JSON yok")
    try:
        data = json.loads(answer[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON okunamadı: {exc}") from exc

    request = None
    if isinstance(data, dict):
        if not isinstance(data.get("plan"), list):
            raise ValueError('"plan" alanı bir liste değil')
        request = parse_rag_request(data.get("rag_istegi"))
        data = data["plan"]
    if not data:
        raise ValueError("plan boş")
    for number, step in enumerate(data, start=1):
        check_step(number, step)
    return data, request


def parse_rag_request(request) -> dict | None:
    """RAG isteğini temizler. Kullanılamazsa None: o zaman RAG kendi sorgusunu kurar.

    İstek eksik diye plan reddedilmez; RAG isteği yardımcı bilgidir, plan değildir.
    """
    if not isinstance(request, dict):
        return None
    query = request.get("sorgu")
    if not isinstance(query, str) or not query.strip():
        return None
    files = request.get("dosyalar")
    # isinstance: {"ad": ...} gibi bir öğe "f in DOCS" denetiminde TypeError verip akışı çökertirdi.
    files = [f for f in files if isinstance(f, str) and f in DOCS] if isinstance(files, list) else []
    return {
        "soru": str(request.get("soru") or ""),
        "sorgu": query.strip(),
        "dosyalar": files,  # boş = bütün indekste ara; uydurma dosya adları atılır
    }


def check_step(number: int, step: dict) -> None:
    """Planın tek bir adımını denetler."""
    if not isinstance(step, dict):
        raise ValueError(f"{number}. adım bir JSON nesnesi değil")
    missing = [key for key in PLAN_KEYS if key not in step]
    if missing:
        raise ValueError(f"{number}. adımda eksik alan: {missing}")
    if step["adim"] != number:
        raise ValueError(f"{number}. sıradaki adımın numarası {step['adim']!r}")
    if step["islem"] not in OPERATIONS:
        raise ValueError(f"{number}. adım: islem {step['islem']!r}, izinliler {OPERATIONS}")

    volume = step["hacim_ul"]
    if not is_number(volume) or volume <= 0:
        raise ValueError(f"{number}. adım: hacim_ul pozitif sayı olmalı, gelen {volume!r}")

    # İsteğe bağlı alan: safety/rules.py'nin sıcaklık kuralı bunu okur.
    temperature = step.get("sicaklik_c")
    if temperature is not None and not is_number(temperature):
        raise ValueError(f"{number}. adım: sicaklik_c sayı olmalı, gelen {temperature!r}")

    check_location(number, "kaynak", step["kaynak"])
    if step["islem"] == "at":
        if step["hedef"] != WASTE:
            raise ValueError(f'{number}. adım: "at" işleminin hedefi "{WASTE}" olmalı')
    else:
        check_location(number, "hedef", step["hedef"])
    # Yoksa "karistir: rezervuar -> plaka" yazılıp hacim kuralı atlatılabilirdi.
    if step["islem"] == "karistir" and step["kaynak"] != step["hedef"]:
        raise ValueError(f'{number}. adım: "karistir" işleminde kaynak ve hedef aynı olmalı')

    # Rezervuardan çekiliyorsa o gözde gerçekten o reaktif olmalı (uydurmayı yakalar).
    place, well = step["kaynak"].split()
    if place == "reservoir":
        if well not in lab.REAGENTS:
            raise ValueError(f"{number}. adım: reservoir {well} boş")
        expected = lab.REAGENTS[well]["name"]
        if step["reaktif"] != expected:
            raise ValueError(
                f"{number}. adım: reservoir {well} içinde {expected!r} var, "
                f"planda {step['reaktif']!r} yazıyor"
            )


def is_number(value) -> bool:
    """Gerçek ve sonlu bir sayı mı? True (bool) ve NaN / Infinity sayı kabul edilmez."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def check_location(number: int, key: str, value) -> None:
    if not isinstance(value, str) or not (
        PLATE_PATTERN.fullmatch(value) or RESERVOIR_PATTERN.fullmatch(value)
    ):
        raise ValueError(
            f'{number}. adım: {key} "plate B1" ya da "reservoir A1" biçiminde '
            f"olmalı, gelen {value!r}"
        )


def build_system_prompt() -> str:
    reagents = "\n".join(
        f"- reservoir {well}: {reagent['name']}" for well, reagent in lab.REAGENTS.items()
    )
    empty = [f"A{i}" for i in range(1, 13) if f"A{i}" not in lab.REAGENTS]
    empty_reservoir = f"reservoir {empty[0]} ... reservoir {empty[-1]}"
    docs = "\n".join(f"- {name}: {about}" for name, about in DOCS.items())
    # f-string içinde gerçek { } yazmak için {{ }} kullanılır.
    return f"""Sen bir laboratuvar sisteminin ana ajanısın ve planlayıcısısın. Verilen
talimatı sıralı adımlara böl. NE yapılacağını yaz; hangi pipetle ve nasıl yapılacağına
karışma. Planı robot çalıştırmadan önce bir RAG Doğrulayıcı, Opentrons dokümanlarında
arama yaparak denetleyecek; ona neyi doğrulaması gerektiğini de sen söyle.

KONUMLAR:
- plate A1 ... plate H12 (96 kuyulu plaka, başlangıçta boş, kuyu başına en fazla
  {lab.PLATE_WELL_MAX_UL} µL)
{reagents}
- {empty_reservoir} (boş rezervuar gözleri, göz başına en fazla {lab.RESERVOIR_WELL_MAX_UL} µL)

DOKÜMAN DOSYALARI (RAG bunlarda arar):
{docs}

ÇIKTI: yalnızca bir JSON nesnesi:
{{"plan": [{{"adim": 1, "islem": "aktar", "kaynak": "reservoir A1", "hedef": "plate B1",
            "hacim_ul": 50, "reaktif": "su"}}],
  "rag_istegi": {{"soru": "RAG'ın doğrulaması gereken nokta (Türkçe, kısa)",
                 "sorgu": "dokümanda aranacak İngilizce metin",
                 "dosyalar": ["yukarıdaki listeden 1-3 dosya adı"]}}}}

KURALLAR:
1. islem yalnızca şunlardan biri: {", ".join(OPERATIONS)}
   - aktar: kaynaktan hedefe sıvı taşı
   - karistir: kuyunun içini karıştır (kaynak ve hedef aynı kuyu; hacim en az
     {lab.PIPETTE['min_volume_ul']} µL ve kuyudaki sıvıdan fazla olamaz)
   - at: kaynaktan çekip çöpe at (hedef "{WASTE}")
2. Her hedef kuyu için ayrı adım yaz. adim 1'den başlayıp birer artar.
3. Kaynak rezervuarsa reaktif, yukarıdaki listedeki adla aynı olmalı. Kaynak
   plakaysa reaktif, kuyudakini kısaca anlatan bir metin olsun.
4. Talimattaki hacimleri aynen yaz; kendiliğinden bölme ya da değiştirme. Talimatın
   istemediği ara kuyu, ara aktarım ya da ek adım ekleme: sıvıyı kaynaktan doğrudan
   hedefe taşı. Pipetin kaç seferde taşıyacağı Yürütücünün işidir.
   Talimat bir kuyunun SON hacmini istiyorsa, o kuyudan sonra çekilen hacmi de hesaba
   kat: son hacim = kuyuya eklenenler − kuyudan çekilenler.
   "Tek seferde X µL" tek bir aktar adımı demektir (pipetin kaç harekette taşıdığı
   önemsizdir). Hedef verilmemişse X µL'nin sığdığı boş bir kuyu seç: X plaka kuyusu
   sınırını aşıyorsa boş bir rezervuar gözü seç.
   Seri dilüsyon (1:n, her kuyunun son hacmi V, ilk kuyu da 1:n seyreltilmiş): aktarılan
   hacim t = V/(n-1). Her kuyuya V µL seyreltici koy (V+t DEĞİL, yalnızca V); ilk kuyuya
   t µL stok ekle; sırayla her kuyuyu karıştırıp t µL'sini bir sonrakine aktar; son
   kuyuyu karıştırıp t µL'sini at. Örnek 1:4, V=150: t=50. Her kuyuya 150 µL seyreltici,
   ilk kuyuya 50 µL stok; kuyu bir an 200 µL olur, 50 µL'si aktarılınca 150 µL kalır.
5. Talimatta belirtilmeyen bir ayrıntı varsa makul bir değer seç.
6. Talimatta bir sıcaklık geçiyorsa ilgili adıma "sicaklik_c" (sayı) alanını ekle;
   geçmiyorsa bu alanı yazma.
7. rag_istegi: planın en riskli ya da en belirsiz noktasını sor (örneğin hacim pipete
   sığar mı, bu işlem hangi komutla yapılır). Sorgu İngilizce olsun: dokümanlar İngilizce."""
