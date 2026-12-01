"""
rag/build_index.py - rag/docs içindeki dokümanları parçalayıp chromadb'ye yazar.

Çalıştırma (venv açıkken, doküman değişince bir kez):
    python -m rag.build_index

Gömme (embedding): her parça, anlamını temsil eden bir sayı listesine çevrilir.
Anlamca yakın metinlerin sayıları da yakındır; arama bu yakınlığa bakar.
İlk çalıştırmada chromadb varsayılan modeli (all-MiniLM-L6-v2) indirir.
Bu model İNGİLİZCE içindir ve metnin yalnızca ilk 256 parçacığını (token) okur;
bu yüzden parçaları kısa tutuyoruz.
"""

import logging
import re
import shutil
import sys
from pathlib import Path

import chromadb
from chromadb.config import Settings

# chromadb 0.6.3 gönderim kapalıyken de zararsız bir uyarı basıyor; gizliyoruz.
logging.getLogger("chromadb.telemetry").setLevel(logging.CRITICAL)

DOCS_DIR = Path(__file__).parent / "docs"
INDEX_DIR = Path(__file__).parent / "index"
COLLECTION = "opentrons_docs"
CHUNK_CHARS = 800


def open_client():
    """İndeksi açar. Kullanım istatistiği gönderimi kapalı."""
    return chromadb.PersistentClient(
        path=str(INDEX_DIR), settings=Settings(anonymized_telemetry=False)
    )


def chunk_text(text: str) -> list[str]:
    """Metni "# Başlık" bölümlerine, uzun bölümleri de paragraflara göre böler.

    Paragraf ortasından kesmiyoruz. Her parça kendi başlığını taşır; yoksa
    "20-300 µL" gibi bir satırın neyle ilgili olduğu anlaşılmaz.
    """
    chunks = []
    for section in re.split(r"(?m)^(?=# )", text):
        if not section.strip():
            continue
        title, _, body = section.partition("\n")
        current = ""
        for paragraph in re.split(r"\n\s*\n", body):
            if not paragraph.strip():
                continue
            # Bu paragraf eklenince sınır aşılıyorsa mevcut parçayı kapat.
            if current and len(current) + len(paragraph) > CHUNK_CHARS:
                chunks.append(f"{title}\n{current}")
                current = ""
            current += ("\n\n" if current else "") + paragraph.rstrip()
        if current:
            chunks.append(f"{title}\n{current}")
    return chunks


def load_chunks() -> tuple[list[str], list[dict], list[str]]:
    """Bütün dokümanları okur; (metinler, kaynak bilgileri, kimlikler) döndürür."""
    texts, metadatas, ids = [], [], []
    for path in sorted(DOCS_DIR.iterdir()):
        if not path.is_file():  # __pycache__ gibi klasörler
            continue
        content = path.read_text(encoding="utf-8")
        if path.suffix == ".txt":
            chunks = chunk_text(content)
        elif path.suffix == ".py":
            chunks = [content]  # örnek protokol bölünürse anlamını yitirir
        else:
            continue
        for number, chunk in enumerate(chunks):
            texts.append(chunk)
            metadatas.append({"kaynak": path.name})
            ids.append(f"{path.name}-{number}")
    return texts, metadatas, ids


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    texts, metadatas, ids = load_chunks()
    # Eski indeksi klasörüyle birlikte sil: silinmiş bir dokümanın parçaları kalmasın.
    # (delete_collection yetmiyordu: chromadb 0.6 eski koleksiyonun klasörünü diskte
    # bırakıyor, her kurulumda rag/index içinde ~1,7 MB'lık bir klasör daha birikiyordu.)
    if INDEX_DIR.exists():
        try:
            shutil.rmtree(INDEX_DIR)
        except OSError as exc:
            sys.exit(f"Eski indeks silinemedi ({exc}). Açık Python pencerelerini kapatıp tekrar dene.")
    client = open_client()
    collection = client.create_collection(COLLECTION)
    collection.add(documents=texts, metadatas=metadatas, ids=ids)
    print(f"{collection.count()} parça indekslendi -> {INDEX_DIR}")


if __name__ == "__main__":
    main()
