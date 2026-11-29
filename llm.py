"""
llm.py - Dil modeline (LLM) açılan TEK kapı.

Ajanlar Gemini'yi tanımaz; sadece şunu bilir:
    cevap = ask(system, user)
Yarın Groq ya da Ollama'ya geçersek yalnızca bu dosya değişir (en alttaki
"Sağlayıcılar" bölümü). hal/base.py'nin cihazlar için yaptığını bu dosya
dil modelleri için yapıyor.

    system = modelin rolü ve kuralları ("sen bir Opentrons programcısısın...")
    user   = o anki istek ("A1'den B1'e 50 µL aktar")
"""

import os
import re
import sys
import time
from pathlib import Path

import httpx2
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

# .env'in yeri, komutun hangi klasörden verildiğine bağlı olmasın.
load_dotenv(Path(__file__).parent / ".env")

# --------------------------------------------------------------------------
# Ayarlar: .env'e LLM_PROVIDER=... / GEMINI_MODEL=... yazılarak değiştirilebilir.
# os.getenv(ad, varsayılan): ad tanımlı değilse varsayılanı verir.
# --------------------------------------------------------------------------
PROVIDER = os.getenv("LLM_PROVIDER", "gemini")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")

MAX_ATTEMPTS = 5          # ilk deneme dahil
FIRST_WAIT_S = 5          # bekleme her denemede iki katına çıkar: 5, 10, 20, 40
MAX_WAIT_S = 60
MAX_SERVER_WAIT_S = 180   # sunucu bundan uzun bekletmek isterse beklemeyip duruyoruz
REQUEST_TIMEOUT_S = 120   # tek bir isteğin en fazla sürebileceği zaman

# İki istek arasında en az bu kadar beklenir (0 = kapalı). Değerlendirmede
# dakikalık limite takılmamak için run_eval.py ayarlar.
min_interval_s = 0
_last_request = 0.0

# --------------------------------------------------------------------------
# Sayaçlar (değerlendirmede "kaç LLM çağrısı harcandı?" sorusu için)
#   calls    : cevap alınan ask() sayısı
#   requests : sunucuya giden istek sayısı (başarısız denemeler dahil)
#   wait_s   : bekleyerek geçen süre (limit ve yeniden deneme beklemeleri)
# --------------------------------------------------------------------------
stats = {"calls": 0, "requests": 0, "wait_s": 0.0}


def reset_stats() -> None:
    """Sayaçları sıfırlar (her deneyin başında çağrılır)."""
    stats["calls"] = 0
    stats["requests"] = 0
    stats["wait_s"] = 0.0


def model_name() -> str:
    """Sonuçlara yazılacak ad: hangi modelle ölçüldüğü karışmasın."""
    return f"{PROVIDER}:{GEMINI_MODEL}" if PROVIDER == "gemini" else PROVIDER


def _wait(seconds: float) -> None:
    stats["wait_s"] += seconds
    time.sleep(seconds)


def _throttle() -> None:
    """Son istekten bu yana min_interval_s geçmediyse kalanı bekler."""
    global _last_request
    # monotonic(): sistem saati değişse de geri gitmeyen sayaç.
    remaining = _last_request + min_interval_s - time.monotonic()
    if min_interval_s and remaining > 0:
        _wait(remaining)
    _last_request = time.monotonic()


# --------------------------------------------------------------------------
# Hata sınıfları: sağlayıcıya özel hataları bu ikisine çeviriyoruz ki ask()
# hangi sağlayıcının kullanıldığını bilmek zorunda kalmasın.
# --------------------------------------------------------------------------
class LLMError(Exception):
    """Beklemekle düzelmeyecek hata (yanlış anahtar, günlük kota bitti ...)."""


class TemporaryLLMError(LLMError):
    """Beklenirse düzelebilecek hata (dakikalık limit, yoğun sunucu, ağ ...)."""

    def __init__(self, message: str, wait_s: float | None = None):
        super().__init__(message)
        self.wait_s = wait_s  # sunucu "şu kadar bekle" dediyse o süre


# --------------------------------------------------------------------------
# Dışarıya açık fonksiyon
# --------------------------------------------------------------------------
def ask(system: str, user: str) -> str:
    """Modele sorar, cevabı metin olarak döndürür.

    Geçici hatada bekleyip tekrar dener; olmazsa LLMError fırlatır.
    """
    if PROVIDER not in PROVIDERS:
        raise LLMError(
            f"Bilinmeyen LLM_PROVIDER: {PROVIDER!r}. Seçenekler: {list(PROVIDERS)}"
        )
    provider = PROVIDERS[PROVIDER]  # Python'da fonksiyon da bir değişkende tutulabilir

    for attempt in range(1, MAX_ATTEMPTS + 1):
        _throttle()
        stats["requests"] += 1
        try:
            answer = provider(system, user)
        except TemporaryLLMError as exc:
            if attempt == MAX_ATTEMPTS:
                raise LLMError(f"{MAX_ATTEMPTS} denemede cevap alınamadı: {exc}") from exc

            # Üstel bekleme: yoğun bir sunucuya hemen tekrar yüklenmeyelim.
            wait = min(FIRST_WAIT_S * 2 ** (attempt - 1), MAX_WAIT_S)
            # Sunucu daha uzun bir süre söylediyse ona uy (+1 sn pay).
            if exc.wait_s is not None:
                wait = max(wait, exc.wait_s + 1)

            # stderr'e yazıyoruz: programın asıl çıktısına (stdout) karışmasın.
            print(
                f"[llm] {exc} -> {wait:.0f} sn sonra tekrar ({attempt}/{MAX_ATTEMPTS})",
                file=sys.stderr,
            )
            _wait(wait)
        else:
            # else: try bloğu hatasız bittiyse çalışır.
            stats["calls"] += 1
            return answer


# --------------------------------------------------------------------------
# Sağlayıcılar
#   Yeni sağlayıcı eklemek için: (system, user) -> str biçiminde bir fonksiyon
#   yaz, hatalarını LLMError / TemporaryLLMError'a çevir, PROVIDERS'a ekle.
# --------------------------------------------------------------------------
_gemini_client = None  # ilk kullanımda oluşturulur, sonra hep aynısı kullanılır


def _ask_gemini(system: str, user: str) -> str:
    global _gemini_client  # fonksiyonun dışındaki değişkeni değiştireceğiz
    if _gemini_client is None:
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY bulunamadı. .env dosyasını kontrol et.")
        _gemini_client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_S * 1000),  # ms
        )

    try:
        response = _gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=user,
            config=types.GenerateContentConfig(system_instruction=system),
        )
    except errors.APIError as exc:
        raise _translate_gemini_error(exc) from exc
    except httpx2.TransportError as exc:  # bağlantı koptu, zaman aşımı ...
        raise TemporaryLLMError(f"Ağ hatası: {exc}") from exc
    except errors.UnknownApiResponseError as exc:  # yarım ya da bozuk yanıt
        raise TemporaryLLMError(f"Gemini yanıtı okunamadı: {exc}") from exc

    if not response.text:
        feedback = response.prompt_feedback
        if feedback and feedback.block_reason:  # istem engellendi: tekrar denemek boşuna
            raise LLMError(f"Gemini isteği engelledi (sebep: {feedback.block_reason}).")
        reason = response.candidates[0].finish_reason if response.candidates else "?"
        # Çoğu zaman tek seferlik olur; tekrar deneyelim.
        raise TemporaryLLMError(f"Gemini boş cevap döndürdü (sebep: {reason}).")
    return response.text


def _translate_gemini_error(exc: errors.APIError) -> LLMError:
    """Gemini hatasını "beklersek düzelir mi?" sorusuna göre sınıflandırır."""
    message = f"Gemini {exc.code} ({GEMINI_MODEL}): {exc.message}"

    if exc.code == 429:  # çok fazla istek
        details = str(exc.details)
        # Günlük kota dolduysa birkaç saniye beklemek işe yaramaz.
        # Kota adı örneği: "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        if "PerDay" in details:
            return LLMError(
                f"{message}\nGünlük ücretsiz kota doldu; yenilenmesini bekle. "
                "(Değerlendirme sürerken model değiştirme: sonuçlar karşılaştırılamaz.)"
            )
        # Sunucunun önerdiği bekleme süresi, örnek: 'retryDelay': '23s'
        match = re.search(r"retryDelay\W+(\d+(?:\.\d+)?)s", details)
        wait_s = float(match.group(1)) if match else None
        if wait_s is not None and wait_s > MAX_SERVER_WAIT_S:
            return LLMError(f"{message}\nSunucu {wait_s:.0f} sn beklenmesini istiyor.")
        return TemporaryLLMError(message, wait_s)

    if exc.code == 408 or (exc.code or 0) >= 500:  # zaman aşımı / sunucu yoğun
        return TemporaryLLMError(message)

    return LLMError(message)  # 400, 403, 404 ...: istek ya da anahtar yanlış


PROVIDERS = {
    "gemini": _ask_gemini,
}
