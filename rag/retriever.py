"""
rag/retriever.py - İndekste arama.

    search(sorgu, k=4)        -> en yakın k parça
    build_query(plan, hata)   -> plandan ve hatadan İNGİLİZCE sorgu

Neden İngilizce? Dokümanlar ve gömme modeli İngilizce. Çeviri için LLM
çağırmıyoruz (kota); planın alanları zaten sınırlı, sabit bir eşleme yetiyor.
"""

import lab_config as lab

HELP = "Önce şunu çalıştır: python -m rag.build_index"

_collection = None  # ilk aramada açılır, sonra hep aynısı kullanılır


class RagError(Exception):
    """İndeks yok ya da açılamadı."""


# Ana ajan hangi dosyaya bakılacağını bu katalogdan seçer (istemine eklenir).
DOCS = {
    "liquids.txt": "aspirate, dispense, mix, air_gap, blow_out: tek tek sıvı komutları",
    "loading.txt": "pipet yükleme, pipet hacim aralıkları",
    "new_labware.txt": "labware yükleme, kuyulara erişim",
    "order_operations.txt": "transfer/distribute/consolidate'in adım sırası, büyük hacmin bölünmesi",
    "parameters.txt": "new_tip, mix_after, air_gap, disposal_volume gibi parametreler",
    "pipette_tips.txt": "uç alma, bırakma, uç yönetimi",
    "sources_destinations.txt": "bir kaynaktan çok hedefe, çok kaynaktan bir hedefe aktarım",
    "trash_and_tip_disposal.txt": "çöp kutusu (TrashBin) ve uç atma: drop_tip, blow_out, fixed_trash, trash_container; sık yapılan hatalar",
    "example_basic_transfer.py": "örnek protokol: tek kuyudan kuyuya aktarım",
    "example_loop_distribute.py": "örnek protokol: döngüyle dağıtım",
    "example_serial_dilution.py": "örnek protokol: seri dilüsyon",
    "example_transfer.py": "örnek protokol: transfer()",
}


def search(sorgu: str, k: int = 4, dosyalar: list[str] | None = None) -> list[str]:
    """Sorguya anlamca en yakın k parçayı, kaynağıyla birlikte döndürür.

    dosyalar: verilirse yalnızca bu dosyaların parçalarında aranır (Ana ajanın seçimi).
    """
    collection = get_collection()
    where = {"kaynak": {"$in": dosyalar}} if dosyalar else None
    try:
        result = collection.query(query_texts=[sorgu], n_results=k, where=where)
    except Exception as exc:  # gömme modeli indirilemedi, indeks bozuk ...
        raise RagError(f"RAG araması yapılamadı: {exc}") from exc
    # Tek sorgu gönderdik; chromadb yine de liste içinde liste döndürür.
    documents, metadatas = result["documents"][0], result["metadatas"][0]
    return [f"[{m['kaynak']}]\n{d}" for d, m in zip(documents, metadatas)]


def get_collection():
    global _collection
    if _collection is None:
        try:
            # chromadb'yi yükleme süresi uzun; RAG kapalıysa hiç yüklenmesin diye burada.
            from rag.build_index import COLLECTION, open_client

            collection = open_client().get_collection(COLLECTION)
            count = collection.count()
        except Exception as exc:
            raise RagError(f"RAG indeksi açılamadı ({exc}). {HELP}") from exc
        # Yarıda kalmış bir kurulum boş indeks bırakır; sessizce RAG'sız çalışmayalım.
        if count == 0:
            raise RagError(f"RAG indeksi boş. {HELP}")
        _collection = collection
    return _collection


def build_query(plan: list[dict], hata: str | None = None) -> str:
    """Planın içeriğine göre İngilizce arama metni kurar."""
    terms = []
    transfers = [s for s in plan if s["islem"] == "aktar"]
    sources = {s["kaynak"] for s in transfers}

    if transfers:
        terms.append("transfer liquid from source well to destination well")
    if len(transfers) > len(sources):  # en az bir kaynak birden çok kez kullanılıyor
        terms.append("distribute from one source to many wells")
    if len(sources) > 1:
        terms.append("new_tip avoid cross-contamination")
    if any(s.startswith("plate") for s in sources):
        terms.append("serial dilution mix_after")
    if any(s["islem"] == "karistir" for s in plan):
        terms.append("mix repetitions volume")
    if any(s["hacim_ul"] > lab.PIPETTE["max_volume_ul"] for s in plan):
        terms.append("volume exceeds pipette capacity tip refilling")
    if hata:
        terms.append(error_terms(hata))
    return ". ".join(terms)


# Bizim ürettiğimiz hata metinleri Türkçe; dokümanlar ve gömme modeli İngilizce.
# Türkçe metni aramaya koymak yerine anlamını İngilizce yazıyoruz.
TURKISH_ERRORS = {
    "Fiziksel hata": "well capacity overflow, aspirate more than the well contains, "
                     "minimum pipette volume, mix volume",
    "İzin verilmeyen kod": "protocol file imports, from opentrons import protocol_api",
    "Zaman aşımı": "protocol run function loop",
    "Protokol hatasız bitti ama": "pick_up_tip aspirate dispense transfer commands in run",
}


def error_terms(hata: str) -> str:
    """Hata metninden arama metni: simülatör hataları İngilizce, bizimkiler Türkçe."""
    for prefix, english in TURKISH_ERRORS.items():
        if hata.startswith(prefix):
            return english
    return hata[:300]  # simülatörün hata metni zaten İngilizce; uzunu kesiyoruz
