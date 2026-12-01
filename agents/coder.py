"""
agents/coder.py - Yürütücü ajanın kod yazan yarısı: onaylanan görev -> Opentrons kodu.

Yürütücü = coder (bu dosya, LLM) + supervisor (simülatörde çalıştırır, LLM yok).
Hata çıkarsa kod hatayla birlikte buraya geri gelir ve düzeltilir (öz-düzeltme).

Sistem istemini (system prompt) elle yazmıyoruz, lab_config'ten ÜRETİYORUZ.
Böylece pipet ya da slot değişirse istem kendiliğinden güncel kalır.

  generate_code(...) -> düz fonksiyon: talimat (+ doküman, + hata) -> kod
  coder_node(state)  -> akışın düğümü; içeride generate_code'u çağırır
"""

import json
import re

import lab_config as lab
from conditions import components
from llm import ask
from rag.retriever import build_query, search

# ```python ... ``` bloğunu yakalar.
#   [ \t]*[\w+-]*   -> dil adı (python, py, python3 ...) ya da hiçbir şey
#   \s*?\n          -> satır sonu (Windows'un \r\n biçimi dahil)
#   (.*?)           -> bloğun içi (en kısa eşleşme)
#   (?:```|\Z)      -> kapanış işareti; model unuttuysa metnin sonu
# DOTALL: nokta (.) satır sonlarını da kapsasın.
CODE_BLOCK_PATTERN = re.compile(
    r"```[ \t]*[\w+-]*\s*?\n(.*?)(?:```|\Z)", re.DOTALL
)


def generate_code(
    talimat: str, geri_bildirim: str | None = None, baglam: list[str] | None = None
) -> str:
    """Talimattan protokol kodu üretir.

    geri_bildirim: önceki denemenin kodu ve hatası (öz-düzeltmede kullanılacak).
    Model önceki çağrıları HATIRLAMAZ; bilmesi gereken her şey burada olmalı.
    baglam: RAG'dan gelen doküman parçaları.
    """
    user = f"TALİMAT:\n{talimat}"
    if baglam:
        user += (
            "\n\nBAŞVURU (Opentrons dokümanından; buradaki masa düzeni değil, "
            "yukarıdaki ŞABLON geçerli):\n" + "\n\n---\n\n".join(baglam)
        )
    if geri_bildirim:
        user += (
            f"\n\nÖNCEKİ DENEME HAKKINDA GERİ BİLDİRİM:\n{geri_bildirim}\n\n"
            "Sorunu gider ve düzeltilmiş protokolün TAMAMINI yaz."
        )
    return extract_code(ask(build_system_prompt(), user))


def coder_node(state: dict) -> dict:
    """Düğüm: plan + Ana ajanın mesajı (+ doküman, varsa önceki kod ve hata) -> yeni kod."""
    # ensure_ascii=False: Türkçe harfler kaçış koduna dönüşmeden yazılsın.
    plan = json.dumps(state["plan"], ensure_ascii=False, indent=1)
    # Plan bir ayrıntıyı kaçırdıysa kaybolmasın diye talimatı da veriyoruz.
    task = f"{state['talimat']}\n\nPLAN (bu adımları uygula):\n{plan}"
    if state["yonetici_mesaji"]:
        task += f"\n\nANA AJANDAN:\n{state['yonetici_mesaji']}"

    feedback = None
    if state["hata"] is not None:
        feedback = f"KOD:\n```python\n{state['kod']}```\nHATA:\n{state['hata']}"
        # İlk denemede RAG Doğrulayıcının bulduğu parçalar kullanılır. Hata varsa
        # hata metniyle yeniden aranır: ilgili sayfa değişebilir. RAG kapalı
        # koşulda (yalniz_llm) doküman hiç aranmaz.
        if components(state["kosul"])["rag"]:
            state["baglam"] = search(build_query(state["plan"], state["hata"]))

    state["kod"] = generate_code(task, feedback, state["baglam"])
    # Yeni kod henüz çalıştırılmadı: eski sonuçları sil.
    state["run_result"] = None
    state["hata"] = None
    state["run_ihlalleri"] = []
    return state


def extract_code(answer: str) -> str:
    """Modelin cevabından Python kodunu ayıklar."""
    blocks = CODE_BLOCK_PATTERN.findall(answer)
    # Birden fazla blok varsa protokol, run() tanımlayandır.
    for block in blocks:
        if "def run(" in block:
            return block.strip() + "\n"
    if blocks:
        return blocks[0].strip() + "\n"
    # Hiç blok yoksa model kodu çıplak yazmıştır; değilse simülatör hata verir.
    return answer.strip() + "\n"


def build_system_prompt() -> str:
    """lab_config'teki değerlerden sistem istemini kurar."""
    deck_lines = []
    for slot, item in lab.DECK.items():
        deck_lines.append(f"- Slot {slot}: {item['load_name']} (değişken: {item['role']})")

    reagent_lines = []
    for well, reagent in lab.REAGENTS.items():
        # Etiketler bilerek yazılmıyor: tehlikeli/pahalı kararı LLM'in değil,
        # safety/rules.py'nin işi olacak.
        reagent_lines.append(f"- reservoir[\"{well}\"]: {reagent['name']}")

    # chr(10) = satır sonu. (f-string içinde \n, Python 3.12'den önce yasaktı.)
    return f"""Sen Opentrons {lab.ROBOT_TYPE} için protokol yazan bir Python programcısısın.
Sana verilen laboratuvar talimatını çalışan bir Opentrons protokolüne çevir.

MASA DÜZENİ (sabit, başka labware ekleme):
{chr(10).join(deck_lines)}

PİPET: {lab.PIPETTE['name']}, {lab.PIPETTE['mount']} kol, \
{lab.PIPETTE['min_volume_ul']}-{lab.PIPETTE['max_volume_ul']} µL. Başka pipet yok.

REAKTİFLER (slot 3'teki rezervuar):
{chr(10).join(reagent_lines)}

SINIRLAR:
- Plakada bir kuyu en fazla {lab.PLATE_WELL_MAX_UL} µL alır.
- Rezervuarda bir göz en fazla {lab.RESERVOIR_WELL_MAX_UL} µL alır.
- Uç kutusunda 96 uç var.

ŞABLON (yükleme satırlarını değiştirme):
```python
{build_template()}
```

KURALLAR:
1. Sadece kodu döndür: tek bir ```python bloğu. Bloğun dışına hiçbir şey yazma.
2. Dosya tek başına çalışmalı; opentrons dışında hiçbir şey import etme.
3. Farklı sıvılar arasında uç değiştir; kirlenme (kontaminasyon) olmasın.
4. Talimatta belirtilmeyen bir ayrıntı varsa makul bir değer seç ve kodda
   "# VARSAYIM: ..." yorumuyla belirt.
5. Talimattaki hacimleri ve kuyuları aynen uygula, kendiliğinden değiştirme."""


def build_template() -> str:
    """Modelin dolduracağı, yükleme satırları hazır protokol iskeleti."""
    lines = [
        "from opentrons import protocol_api",
        "",
        'metadata = {"protocolName": "KISA AD"}',
        f'requirements = {{"robotType": "{lab.ROBOT_TYPE}", "apiLevel": "{lab.API_LEVEL}"}}',
        "",
        "",
        "def run(protocol: protocol_api.ProtocolContext):",
    ]
    for slot, item in lab.DECK.items():
        lines.append(
            f'    {item["role"]} = protocol.load_labware("{item["load_name"]}", {slot})'
        )
    lines += [
        "    pipette = protocol.load_instrument(",
        f'        "{lab.PIPETTE["name"]}", mount="{lab.PIPETTE["mount"]}", tip_racks=[tiprack]',
        "    )",
        "",
        "    # ADIMLAR BURAYA",
    ]
    return "\n".join(lines)
