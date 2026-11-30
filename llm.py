"""
llm.py - Dil modeline (LLM) açılan TEK kapı.

Ajanlar Gemini'yi ya da Groq'u tanımaz; sadece şunu bilir:
    cevap = ask(system, user)
Sağlayıcı .env'deki LLM_PROVIDER ile seçilir (groq / gemini / ollama). Tek bir
komut için de seçilebilir (PowerShell):  $env:LLM_PROVIDER="ollama"; python main.py "..."
Yeni bir
sağlayıcı eklemek için yalnızca bu dosya değişir (en alttaki "Sağlayıcılar"
bölümü). hal/base.py'nin cihazlar için yaptığını bu dosya dil modelleri için yapıyor.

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
# Ayarlar: .env'e LLM_PROVIDER=... / GROQ_MODEL=... yazılarak değiştirilebilir.
# os.getenv(ad, varsayılan): ad tanımlı değilse varsayılanı verir.
# --------------------------------------------------------------------------
PROVIDER = os.getenv("LLM_PROVIDER", "gemini")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
# Cevap sınırı açıkça verilir. Verilmezse Groq o dakikada kalan token bütçesini
# sınır sayıyor gibi davranıyor: bütçe azken akıl yürüten model düşünmeyi bitirip
# cevaba geçemeden kesiliyor (boş cevap, finish_reason=length). Açık sınırla Groq
# bunun yerine 429 + bekleme süresi döndürür. İstem (~3K) + bu sınır, ücretsiz
# katmanın dakikalık 8K token sınırının altında kalmalı.
GROQ_MAX_TOKENS = int(os.getenv("GROQ_MAX_TOKENS", "4500"))
# gpt-oss gibi akıl yürüten modellerin düşünme miktarı: low / medium / high.
# low düşünme token'larını yarıya indirir (1284 -> 615) ama değerlendirmede kurallara
# uyumu düşürdü (15 koşuda 8 başarı; medium ile 10). Bu yüzden varsayılan medium.
GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "medium")
# Yerel model (Ollama): hızlı deneme ve hata ayıklama için; kota ve bekleme yok.
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.5:9b")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
# Ollama'nın varsayılan bağlamı RAG parçalı istemlerimize yetmez; açıkça büyütüyoruz.
OLLAMA_CONTEXT = int(os.getenv("OLLAMA_CONTEXT", "16384"))
# Model ilk çağrıda ekran kartına yüklenir (~1,5 dk); bu yüzden süre sınırı uzun.
OLLAMA_TIMEOUT_S = 600

# Ücretsiz katmanın günlük istek sınırı. run_eval.py varsayılan olarak bu
# kadarını harcar; sınırı bilinmeyen sağlayıcıda 0 = sınırsız.
DAILY_REQUEST_LIMITS = {"gemini": 20}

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
    models = {"gemini": GEMINI_MODEL, "groq": GROQ_MODEL, "ollama": OLLAMA_MODEL}
    if PROVIDER not in models:
        return PROVIDER
    name = f"{PROVIDER}:{models[PROVIDER]}"
    # Düşünme ayarı sonucu değiştirir; farklı ayarla ölçülen sonuçlar karışmasın.
    if PROVIDER == "groq" and "gpt-oss" in GROQ_MODEL and GROQ_REASONING_EFFORT:
        name += f"@{GROQ_REASONING_EFFORT}"
    return name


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


_groq_client = None


def _ask_groq(system: str, user: str) -> str:
    """Groq: OpenAI biçimli HTTP API. Ayrı bir paket gerekmez, httpx2 yeter."""
    global _groq_client
    if _groq_client is None:
        key = os.getenv("GROQ_API_KEY")
        if not key:
            raise LLMError("GROQ_API_KEY bulunamadı. .env dosyasını kontrol et.")
        _groq_client = httpx2.Client(
            headers={"Authorization": f"Bearer {key}"}, timeout=REQUEST_TIMEOUT_S
        )

    body = {
        "model": GROQ_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_completion_tokens": GROQ_MAX_TOKENS,
    }
    if GROQ_REASONING_EFFORT and "gpt-oss" in GROQ_MODEL:  # diğer modeller bu alanı tanımaz
        body["reasoning_effort"] = GROQ_REASONING_EFFORT
    try:
        response = _groq_client.post(GROQ_URL, json=body)
    except httpx2.TransportError as exc:  # bağlantı koptu, zaman aşımı ...
        raise TemporaryLLMError(f"Ağ hatası: {exc}") from exc
    if response.status_code != 200:
        raise _translate_groq_error(response)

    try:
        choice = response.json()["choices"][0]
        text = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise TemporaryLLMError(f"Groq yanıtı okunamadı: {exc}") from exc
    if not text:
        # Çoğu zaman tek seferlik olur; tekrar deneyelim.
        raise TemporaryLLMError(
            f"Groq boş cevap döndürdü (sebep: {choice.get('finish_reason', '?')})."
        )
    return text


def _translate_groq_error(response) -> LLMError:
    """Groq hatasını "beklersek düzelir mi?" sorusuna göre sınıflandırır."""
    try:
        detail = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        detail = response.text[:300]
    message = f"Groq {response.status_code} ({GROQ_MODEL}): {detail}"
    code = response.status_code

    if code == 429:  # çok fazla istek ya da token
        # Günlük sınır dolduysa birkaç saniye beklemek işe yaramaz.
        # Örnek: "Rate limit reached ... on requests per day (RPD)" / "tokens per day (TPD)"
        if "per day" in detail.lower():
            return LLMError(
                f"{message}\nGünlük ücretsiz kota doldu; yenilenmesini bekle. "
                "(Değerlendirme sürerken model değiştirme: sonuçlar karşılaştırılamaz.)"
            )
        # Sunucunun önerdiği bekleme süresi: retry-after başlığı (saniye)
        wait_s = None
        try:
            wait_s = float(response.headers.get("retry-after"))
        except (TypeError, ValueError):
            pass
        if wait_s is not None and wait_s > MAX_SERVER_WAIT_S:
            return LLMError(f"{message}\nSunucu {wait_s:.0f} sn beklenmesini istiyor.")
        return TemporaryLLMError(message, wait_s)

    if code == 408 or code >= 500:  # zaman aşımı / sunucu yoğun
        return TemporaryLLMError(message)

    return LLMError(message)  # 400, 401, 404 ...: istek, anahtar ya da model adı yanlış


_ollama_client = None


def _ask_ollama(system: str, user: str) -> str:
    """Ollama'nın kendi API'si (/api/chat). OpenAI biçimli uç bağlam boyunu
    (num_ctx) almadığı için onu kullanmıyoruz."""
    global _ollama_client
    if _ollama_client is None:
        _ollama_client = httpx2.Client(timeout=OLLAMA_TIMEOUT_S)

    body = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "think": False,  # düşünme modu cevabı çok uzatıyor; JSON ve kod için gerekmiyor
        "options": {"num_ctx": OLLAMA_CONTEXT},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    try:
        response = _ollama_client.post(f"{OLLAMA_URL}/api/chat", json=body)
    except httpx2.ConnectError as exc:
        # Sunucu kapalı: beklemekle açılmaz.
        raise LLMError(
            f"Ollama'ya bağlanılamadı ({OLLAMA_URL}). Çalıştır: ollama serve"
        ) from exc
    except httpx2.TransportError as exc:  # zaman aşımı, bağlantı koptu ...
        raise TemporaryLLMError(f"Ollama ağ hatası: {exc}") from exc

    if response.status_code != 200:
        try:
            detail = response.json()["error"]
        except (ValueError, KeyError, TypeError):
            detail = response.text[:300]
        message = f"Ollama {response.status_code} ({OLLAMA_MODEL}): {detail}"
        if response.status_code == 404:  # model indirilmemiş
            raise LLMError(f"{message}\nİndir: ollama pull {OLLAMA_MODEL}")
        if response.status_code >= 500:  # bellek yetmedi, model yüklenemedi ...
            raise TemporaryLLMError(message)
        raise LLMError(message)

    try:
        text = response.json()["message"]["content"]
    except (ValueError, KeyError, TypeError) as exc:
        raise TemporaryLLMError(f"Ollama yanıtı okunamadı: {exc}") from exc
    if not text:
        raise TemporaryLLMError("Ollama boş cevap döndürdü.")
    return text


PROVIDERS = {
    "gemini": _ask_gemini,
    "groq": _ask_groq,
    "ollama": _ask_ollama,
}
