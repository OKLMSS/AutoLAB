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

Hacim hesabı LLM'e bırakılmaz: önce plan, kodun sanal masasında adım adım
uygulanır (safety/physical.py). Taşma, boş kuyudan çekme, pipet alt sınırının
altı gibi bir sorun varsa LLM hiç çağrılmadan plan reddedilir. Sorun yoksa
her kuyunun hesaplanmış son içeriği LLM'e verilir; LLM bu sayıları talimatla
karşılaştırır ("her kuyunun son hacmi 100 µL" istendi mi, plan bunu sağlıyor mu?).

DİKKAT: Karar LLM'indir, yanılabilir. Bu yüzden güvenlik kapısı DEĞİLDİR:
güvenlik kuralları (safety/rules.py) ve insan onayı ondan bağımsız çalışır.
"""

import json

import lab_config as lab
from conditions import components
from llm import ask
from rag.retriever import build_query, search
from safety.physical import check_plan, describe_contents_detailed

PHYSICAL_SOURCE = "[fiziksel denetim]"
OFF = "doğrulama kapalı"


def rag_check_node(state: dict) -> dict:
    """Düğüm: plan + talimat + Ana ajanın isteği + doküman parçaları -> rag_raporu (ve baglam).

    Karşılaştırma koşuluna göre (conditions.py) bazı adımlar atlanır:
      rag=False         -> doküman aranmaz (Yürütücü de dokümansız yazar)
      fiziksel=False    -> plan kodla denetlenmez
      dogrulayici=False -> LLM'e sorulmaz; plan denetimden geçtiyse kabul edilir
    """
    parts = components(state["kosul"])
    if parts["fiziksel"]:
        problems, contents = check_plan(state["plan"])
    else:
        problems, contents = [], None
    if problems:
        # Bu plan hangi kodla yazılırsa yazılsın fiziksel olarak yapılamaz: kod
        # yazıp denemeleri boşa harcamadan, gerekçesiyle Ana ajana geri dönülür.
        state["rag_raporu"] = {
            "uygun": False,
            "gerekce": "Plan fiziksel olarak yapılamaz (kodla hesaplandı): " + "; ".join(problems),
            "varsayimlar": [],
            "kaynaklar": [PHYSICAL_SOURCE],
        }
        return state
    if contents is not None:
        state["plan_icerigi"] = describe_contents_detailed(contents)

    request = state["rag_istegi"]
    if not parts["rag"]:
        state["baglam"] = []
    elif request:
        state["baglam"] = search(request["sorgu"], dosyalar=request["dosyalar"] or None)
    else:
        state["baglam"] = search(build_query(state["plan"]))
    # Bulunan parçalar Yürütücüye de verilir: aynı aramayı iki kez yapmayalım.
    sources = [chunk.split("\n")[0] for chunk in state["baglam"]]  # "[dosya.txt]"

    if not parts["dogrulayici"]:
        # Doğrulayıcı ajan kapalı: plan (varsa fiziksel denetimden geçmiş haliyle) kabul.
        what = "fiziksel denetimden geçti" if parts["fiziksel"] else "plan denetlenmedi"
        state["rag_raporu"] = {
            "uygun": True,
            "gerekce": f"{OFF} ({state['kosul']}): {what}",
            "varsayimlar": [],
            "kaynaklar": sources + ([PHYSICAL_SOURCE] if parts["fiziksel"] else []),
        }
        return state

    answer = ask(build_system_prompt(), build_user_prompt(state))
    try:
        ok, reason, assumptions = parse_report(answer)
    except ValueError as exc:
        # Rapor okunamadı: görevi suçsuz yere durdurmayalım; asıl hakem simülatör.
        # Ama sessizce geçmesin: raporda ve geçmişte görünür.
        ok, reason, assumptions = True, f"RAG raporu okunamadı ({exc})", []
    # Model kendi kontrol listesinde "tutmuyor" yazıp yine de "uygun" diyebiliyor
    # (değerlendirmede görüldü). Listeyle karar çelişirse liste kazanır.
    mismatches = failed_checks(answer)
    if ok and mismatches:
        ok = False
        reason = "Talimatla uyuşmuyor: " + "; ".join(mismatches)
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


def failed_checks(answer: str) -> list[str]:
    """Raporun "kontroller" listesinde tutmayan maddeler: "istenen (planda: ...)".

    Liste yoksa ya da okunamazsa boş döner; karar o zaman "uygun" alanına kalır.
    """
    start, end = answer.find("{"), answer.rfind("}")
    try:
        checks = json.loads(answer[start : end + 1]).get("kontroller")
    except (json.JSONDecodeError, AttributeError, ValueError):
        return []
    if not isinstance(checks, list):
        return []
    return [
        f"{item.get('istenen', '?')} (planda: {item.get('planda', '?')})"
        for item in checks
        if isinstance(item, dict) and item.get("tutuyor") is False
    ]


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
- Hacmin pipetin ÜST sınırını aşması: robot bunu birkaç seferde taşır. Talimattaki
  "tek seferde" planda TEK bir aktar adımı demektir; pipetin o adımı kaç harekette
  taşıdığı talimatla çelişmez.
- Tehlikeli ya da pahalı reaktif: o karar ayrı güvenlik kurallarınındır.
- Planın dili: "aktar", "karistir", "at" Opentrons komutu DEĞİLDİR, soyut adımlardır;
  Yürütücü bunları transfer/mix gibi komutlara çevirir. Komut adı yüzünden reddetme
  (değerlendirmede doğru bir plan "karistir diye komut yok" denerek reddedildi).

KONTROLLER (önce bunu yap): Kuyuların plan sonundaki içeriği, her reaktifin ORANI ve
genel TOPLAM sana HESAPLANMIŞ olarak verilir ("PLAN SONUNDA KUYULAR"). Talimattaki HER
sayısal hedefi (son hacim, oran, aktarılacak hacim, kuyu sayısı, hangi kuyular) ayrı bir
madde olarak "kontroller" listesine yaz ve verilen değerle karşılaştır. Kuyu kuyu bak:
hedef "her kuyu" diyorsa tek bir kuyunun tutmaması yeter.
Örnek: {{"istenen": "her kuyunun son hacmi 100 µL", "planda": "A1-A7: 50 µL, A8: 100 µL",
"tutuyor": false}}. Talimatta sayısal hedef yoksa boş liste ver.

HESAP YAPMA: Bölme, çarpma, yüzde ve toplama işlemlerini SEN yapma; hepsi yukarıdaki
listede hazır verilir ("oranlar:" ve "TOPLAM:" satırları). Yalnızca verilen sayıyla
talimattaki hedefi karşılaştır. Bir hedefi denetlemek için gereken sayı listede YOKSA,
kendin hesaplamaya çalışma: o maddeyi "tutuyor": true bırak ve gerekçende hesaplanmadığını
yaz. (Elle yapılan hesaplar değerlendirmede yanlış çıktı ve doğru planlar reddedildi.)

TALİMATTAKİ SAYILAR DENEYİ ANLATIR, PLANIN ADIM SAYISINI DEĞİL. "8 adımlı seri dilüsyon"
demek, plakada sırayla 8 kuyunun seyreltilmesi demektir; planın kaç satır olduğuyla ilgisi
yoktur. Bir kuyuyu doldurmak için plan birden çok "aktar" adımı yazabilir, bu normaldir.
Planın adım sayısını talimattaki sayıyla KARŞILAŞTIRMA ve adım sayısı yüzünden REDDETME
(değerlendirmede doğru bir plan "8 adım istendi, planda 15 adım var" denerek reddedildi).
Aynı şekilde "8 kuyu" bir kuyu sayısıdır, "100 µL son hacim" kuyudaki hacimdir: bunları
yukarıdaki hesaplanmış listeden oku.

VARSAYIMLAR: Talimatı planla karşılaştır. Kullanıcının YAZMADIĞI halde planın seçtiği
kaynak, hedef, reaktif, hacim ya da kuyu sayısını yaz; her biri tek kısa madde olsun.
Parantez içinde talimattan AYNEN alıntı yap; talimatta geçmeyen bir kelime yazma. Talimat
o bilgiyi hiç vermiyorsa "(talimatta yok)" yaz. Örnek biçim:
  "hedef: plate A1 (talimatta yalnızca \\"kap\\" yazıyor)"
  "hedef: reservoir A6 (talimatta yok)"
Talimatta açıkça yazanları YAZMA. Robotun nasıl çalışacağına dair ayrıntıları (uç
değişimi, akış hızı, air_gap, disposal_volume gibi parametreler) YAZMA. Belirsiz bir
şey yoksa boş liste ver.

GEREKÇE: Ret ise hangi adımın ya da kuyunun tutmadığını, talimatın ne istediğini ve
planın ne verdiğini yaz. Yeni hacim, oran ya da adım ÖNERME: düzeltmeyi Ana ajan yapar,
sayıları o hesaplar; elle hesaplanan öneriler yanlış çıkabiliyor.

ÇIKTI: yalnızca bir JSON nesnesi:
{{"kontroller": [{{"istenen": "...", "planda": "...", "tutuyor": true ya da false}}],
  "uygun": true ya da false,
  "gerekce": "ret ise hangi adım/kuyu tutmuyor: istenen ve plandaki; uygunsa kısa özet",
  "varsayimlar": ["alan: planın seçtiği (talimattan alıntı ya da talimatta yok)"]}}"""


def build_user_prompt(state: dict) -> str:
    plan = json.dumps(state["plan"], ensure_ascii=False)
    docs = "\n\n---\n\n".join(state["baglam"])
    question = ""
    if state["rag_istegi"] and state["rag_istegi"]["soru"]:
        question = f"\n\nANA AJANIN SORUSU (özellikle bunu doğrula):\n{state['rag_istegi']['soru']}"
    contents = state.get("plan_icerigi") or "(hesaplanmadı)"
    return (
        f"TALİMAT:\n{state['talimat']}\n\nPLAN:\n{plan}\n\n"
        f"PLAN SONUNDA KUYULAR (oranlar ve toplamlar dahil, hepsi kodla hesaplandı; "
        f"reaktif gözleri hariç):\n{contents}"
        f"{question}\n\nDOKÜMAN PARÇALARI:\n{docs}"
    )
