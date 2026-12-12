"""
web/server.py - Tarayıcı arayüzünün sunucusu. Yalnızca Python'un kendi kütüphanesi
kullanılır; yeni paket kurmak gerekmez.

Çalıştırma (venv açıkken, proje klasöründe):
    python arayuz.py                      (tarayıcıda http://127.0.0.1:8000 açılır)
    python arayuz.py --port 8080 --tarayici-acma

Arayüz ajanların akışını DEĞİŞTİRMEZ. main.py ne yapıyorsa onu yapar
(orchestrator.run), yalnızca terminal yerine tarayıcıyı kullanır:
  - talimat ve koşul tarayıcıdan gelir,
  - insan onayı tarayıcıdaki "Onayla / Reddet" ile verilir (web_approver),
  - ilerleme orchestrator.run(observer=...) ile izlenir,
  - dil modeli (Groq / Ollama) llm.configure() ile değiştirilir; .env'e yazılmaz.

Aynı anda tek çalıştırma yapılır: llm.stats ve sağlayıcı ayarları ortaktır.

Güvenlik: sunucu yalnızca 127.0.0.1'de dinler. Açık başka bir sitenin, tarayıcın
üzerinden bu sunucuya istek atıp kotanı harcamaması için Host başlığı denetlenir,
POST yalnızca application/json ile kabul edilir (tarayıcı başka siteden gelen JSON
isteğini önce sorar, biz izin vermeyiz) ve Origin başlığı varsa bu sunucu olmalıdır.
"""

import argparse
import json
import os
import re
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2

import lab_config as lab
import llm
import orchestrator
from conditions import CONDITIONS, DEFAULT
from rag.retriever import RagError
from safety import rules
from safety.nodes import STAGE_FINAL, format_step
from safety.physical import Bench, plan_operations
from state import new_state

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
EXPERIMENTS_PATH = ROOT / "tests" / "experiments.json"
INDEX_PATH = ROOT / "rag" / "index" / "chroma.sqlite3"

DEFAULT_PORT = 8000
MAX_BODY_BYTES = 64 * 1024
MAX_INSTRUCTION_CHARS = 2000
KEEP_JOBS = 20                       # bellekte tutulan son çalıştırma sayısı
PLACEHOLDER_KEY = "buraya_anahtar"   # .env.example'daki örnek değer: anahtar sayılmaz
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
# Anahtar yokken önerilen Groq modelleri (.env.example'daki liste)
SUGGESTED_GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
# Sohbet modeli olmayanlar (ses, konuşma, içerik denetimi): listede gösterilmez.
NOT_CHAT = ("whisper", "tts", "guard", "orpheus", "playai")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}
# Sayfa yalnızca kendi dosyalarını yükleyebilir; dışarıdan yazı tipi, betik vb. yok.
PAGE_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

JOB_PATH = re.compile(r"/api/is/([0-9a-f]{10})(?:/(onay|durdur))?")
PROBLEM_PLACE = re.compile(r"^((?:plate|reservoir) [A-H]\d{1,2}):")
TIP_PATTERN = re.compile(r"^Picking up tip from ([A-H]\d{1,2}) of ")

_jobs: dict[str, "Job"] = {}
_jobs_lock = threading.Lock()   # _jobs ve "aynı anda tek çalıştırma" kuralı için
_key_from_ui = False            # Groq anahtarı arayüzden mi girildi (yoksa .env'den)


class Stopped(Exception):
    """Kullanıcı çalıştırmayı arayüzden durdurdu."""


# --------------------------------------------------------------------------
# Bir çalıştırma: arka planda orchestrator.run, önde tarayıcının okuduğu özet
# --------------------------------------------------------------------------
class Job:
    def __init__(self, talimat: str, kosul: str):
        self.id = uuid.uuid4().hex[:10]
        self.talimat = talimat
        self.kosul = kosul
        self.provider = llm.PROVIDER
        self.model = llm.model_name()
        self.created = datetime.now().astimezone()
        self.started = time.monotonic()
        self.finished: float | None = None
        self.status = "calisiyor"   # calisiyor / onay_bekliyor / bitti / basarisiz / iptal / durduruldu / hata
        self.node: str | None = None   # şu an çalışan düğüm
        self.last_node: str | None = None   # bitince: en son çalışan (ya da hata veren) düğüm
        # Son durumun tarayıcıya gidecek özeti; ilk düğüm başlamadan da alanları dolu olsun.
        self.view: dict = build_view(new_state(talimat, kosul))
        self.error: str | None = None
        self.approval: dict | None = None   # bekleyen onay sorusu
        self.stats: dict | None = None      # bitince LLM sayaçları
        self.version = 0                    # her değişiklikte artar; tarayıcı yeniden çizer
        self._state: dict | None = None
        self._answer = False
        self._answered = threading.Event()
        self._stop = False
        self._lock = threading.Lock()

    # Arka plan iş parçacığında çalışır ------------------------------------
    def run(self) -> None:
        llm.reset_stats()
        state = None
        try:
            state = orchestrator.run(
                self.talimat, approver=self._approver(), kosul=self.kosul, observer=self.observe
            )
            status, error = state["durum"], None
        except Stopped:
            status, error = "durduruldu", "Arayüzden durduruldu. O ana kadar yapılanlar aşağıda."
        except llm.LLMError as exc:
            status, error = "hata", f"Modelden cevap alınamadı: {exc}"
        except RagError as exc:
            status, error = "hata", str(exc)
        except Exception as exc:  # arayüz açık kalsın; ayrıntı terminale yazılır
            traceback.print_exc()
            status, error = "hata", f"Beklenmeyen hata ({type(exc).__name__}): {exc}"
        view = self._view_of(state or self._state)
        with self._lock:
            self.last_node = self.node
            self.view, self.node = view, None
            self.stats = dict(llm.stats)
            self.status, self.error = status, error
            self.finished = time.monotonic()
            self.approval = None
            self.version += 1
        print(f"[arayüz] {self.id} bitti: {status} ({self.model})")

    def observe(self, state: dict, node: str) -> None:
        """orchestrator.run her düğümden önce çağırır; durdurma isteği burada uygulanır."""
        self._state = state
        if self._stop:
            raise Stopped
        view = self._view_of(state)
        with self._lock:
            self.view, self.node = view, node
            self.version += 1

    def _view_of(self, state: dict | None) -> dict:
        if state is None:
            return self.view
        try:
            return build_view(state)
        except Exception:  # görünüm hatası ajanların akışını bozmasın
            traceback.print_exc()
            return self.view

    def _approver(self):
        """approval_node'un çağırdığı onaylayan. Adı onay kaydına (approvals.log) yazılır."""

        def web_approver(state: dict, stage: str, reasons: list[dict]) -> bool:
            question = approval_view(state, stage, reasons)
            with self._lock:
                self._answered.clear()
                self._answer = False
                if self._stop:
                    raise Stopped
                self.approval = question
                self.status = "onay_bekliyor"
                self.version += 1
            self._answered.wait()   # tarayıcıdan cevap ya da durdurma gelene kadar
            with self._lock:
                self.approval = None
                self.status = "calisiyor"
                self.version += 1
                # "Durdur" bir ret değildir: onay kaydına yazılmadan akış durur.
                if self._stop:
                    raise Stopped
                return self._answer

        return web_approver

    # Sunucu (istek) iş parçacıklarından çağrılır ---------------------------
    def answer(self, approved: bool) -> bool:
        with self._lock:
            # İkinci tıklama (ya da ikinci sekme) ilk cevabı değiştiremez.
            if self.approval is None or self._answered.is_set():
                return False
            self._answer = approved
            self._answered.set()
            return True

    def stop(self) -> None:
        with self._lock:
            self._stop = True
            self._answered.set()   # onay bekliyorsa beklemeyi bitir (ret yazılmaz, akış durur)
            self.version += 1

    @property
    def active(self) -> bool:
        return self.finished is None

    def to_json(self) -> dict:
        with self._lock:
            end = self.finished if self.finished is not None else time.monotonic()
            answered = self._answered.is_set()
            status = "calisiyor" if self.status == "onay_bekliyor" and answered else self.status
            return {
                "id": self.id,
                "talimat": self.talimat,
                "kosul": self.kosul,
                "kosul_adi": CONDITIONS[self.kosul]["ad"],
                "saglayici": self.provider,
                "model": self.model,
                "baslangic": self.created.isoformat(timespec="seconds"),
                "sure_s": round(end - self.started, 1),
                "bitti": self.finished is not None,
                "durum": status,
                "durdurma_istendi": self._stop and self.finished is None,
                "calisan_dugum": self.node if self.finished is None else None,
                # Hata ya da durdurmada akışın kaldığı düğüm (arayüz o istasyonu işaretler).
                "son_dugum": self.last_node,
                "hata_mesaji": self.error,
                # Cevap verildiyse soru artık gösterilmez (düğmeye ikinci kez basılmasın).
                "onay": None if answered else self.approval,
                "llm": dict(self.stats if self.stats is not None else llm.stats),
                "surum": self.version,
                "ayrinti": self.view,
            }

    def summary(self) -> dict:
        with self._lock:
            return {
                "id": self.id,
                "talimat": self.talimat,
                "durum": self.status,
                "model": self.model,
                "kosul": self.kosul,
                "baslangic": self.created.isoformat(timespec="seconds"),
            }


# --------------------------------------------------------------------------
# State -> tarayıcının göstereceği özet (JSON'a çevrilebilir, bağımsız kopya)
# --------------------------------------------------------------------------
def build_view(state: dict) -> dict:
    attempts = []
    for item in state["gecmis"]:
        if item["dugum"] == "coder":
            attempts.append({"deneme": len(attempts) + 1, "kod": item["kod"], "hata": None,
                             "calisti": False})
        elif item["dugum"] == "supervisor" and attempts:
            attempts[-1].update(hata=item["hata"], calisti=True)

    result = state["run_result"]
    robot = None
    if result is not None:
        robot = {
            "basarili": result.success,
            "hata": result.error,
            "log": result.log,
            "islem_sayisi": None if result.operations is None else len(result.operations),
        }
    view = {
        "durum": state["durum"],
        "plan": state["plan"],
        "plan_satirlari": [format_step(step) for step in state["plan"] or []],
        "rag_istegi": state["rag_istegi"],
        "rag_raporu": state["rag_raporu"],
        "rag_reddi": state["rag_reddi"],
        "yeniden_plan": state["yeniden_plan"],
        "plan_icerigi": state["plan_icerigi"],
        "baglam": state["baglam"],
        "gorev_onaylandi": state["gorev_onaylandi"],
        "yonetici_mesaji": state["yonetici_mesaji"],
        "onay_gerekiyor": state["onay_gerekiyor"],
        "onay_nedenleri": [item["aciklama"] for item in state["onay_nedenleri"]],
        "onaylar": state["onaylar"],
        "onaylandi": state["onaylandi"],
        "hata": state["hata"],
        "deneme_sayisi": state["deneme_sayisi"],
        "max_deneme": state["max_deneme"],
        "denemeler": attempts,
        "robot": robot,
        "run_ihlalleri": [item["aciklama"] for item in state["run_ihlalleri"]],
        "sonuc_mesaji": state["sonuc_mesaji"],
        # Her kaydın "kod" alanı denemelerde zaten var; tekrar gönderilmez.
        "gecmis": [{k: v for k, v in item.items() if k != "kod"} for item in state["gecmis"]],
        "masa": deck_view(state),
    }
    # Gidiş-dönüş: sonradan değişen listelerle bağı kopar, JSON'a çevrilemeyen kalmaz.
    return json.loads(json.dumps(view, ensure_ascii=False, default=str))


def deck_view(state: dict) -> dict:
    """Masadaki kuyuların durumu: plana göre (kod yazılmadan) ve simülasyona göre."""
    view: dict = {"plan": None, "simulasyon": None}
    if state["plan"]:
        view["plan"] = bench_view(plan_operations(state["plan"]))
    result = state["run_result"]
    if result is not None and result.success and result.operations is not None:
        tips = []
        for line in result.log:
            match = TIP_PATTERN.match(line.strip())
            if match:
                tips.append(match.group(1))
        view["simulasyon"] = bench_view(result.operations, tips)
    return view


def bench_view(operations: list[dict], tips: list[str] | None = None) -> dict:
    """Robot adımlarını safety/physical.py'deki sanal masada uygular (LLM yok)."""
    bench = Bench()
    order: dict[str, int] = {}   # kuyunun ilk sıvı aldığı sıra (arayüzde dolma sırası)
    for op in operations:
        bench.apply(op)
        place = op.get("yer")
        if op["op"] in ("bosalt", "ufle") and place and place != "cop" and place not in order:
            order[place] = len(order)
    problems = list(dict.fromkeys(bench.problems))

    wells: dict[str, dict] = {}
    for place, content in bench.wells.items():
        wells[place] = {
            "toplam": round(sum(content.values()), 3),
            "icerik": {k: round(v, 3) for k, v in content.items() if v > 0.01},
            "sira": order.get(place),
            "sorunlar": [],
        }
    for problem in problems:
        match = PROBLEM_PLACE.match(problem)
        if match:
            empty = {"toplam": 0, "icerik": {}, "sira": None, "sorunlar": []}
            wells.setdefault(match.group(1), empty)["sorunlar"].append(problem)
    drawn = {
        well: round(lab.RESERVOIR_WELL_MAX_UL - bench.wells[f"reservoir {well}"].get(well, 0), 3)
        for well in lab.REAGENTS
    }
    return {"kuyular": wells, "cekilen": drawn, "sorunlar": problems, "uclar": tips}


def approval_view(state: dict, stage: str, reasons: list[dict]) -> dict:
    report = state["rag_raporu"]
    result = state["run_result"]
    return {
        "asama": stage,
        "nedenler": [reason["aciklama"] for reason in reasons],
        "plan": [format_step(step) for step in state["plan"] or []],
        "rag": None if report is None else {"uygun": report["uygun"], "gerekce": report["gerekce"]},
        # Plan ile kod farklı olabilir: insan robotun gerçekte yapacaklarını görmeli.
        "robot_adimlari": result.log if stage == STAGE_FINAL and result is not None else [],
    }


# --------------------------------------------------------------------------
# Ayarlar, model listeleri, bağlantı denemesi
# --------------------------------------------------------------------------
def groq_key() -> str:
    key = (os.getenv("GROQ_API_KEY") or "").strip()
    return "" if key == PLACEHOLDER_KEY else key


def settings_view() -> dict:
    return {
        "saglayici": llm.PROVIDER,
        "saglayicilar": list(llm.PROVIDERS),
        "model": llm.model_name(),
        "groq_model": llm.GROQ_MODEL,
        "groq_dusunme": llm.GROQ_REASONING_EFFORT,
        "dusunme_secenekleri": [effort for effort in llm.REASONING_EFFORTS if effort],
        "groq_anahtar": bool(groq_key()),
        "groq_anahtar_kaynagi": "arayüz" if _key_from_ui else ".env",
        "ollama_model": llm.OLLAMA_MODEL,
        "ollama_adres": llm.OLLAMA_URL,
        "ollama_baglam": llm.OLLAMA_CONTEXT,
    }


SETTING_NAMES = {   # tarayıcıdaki ad -> llm.configure() parametresi
    "saglayici": "provider",
    "groq_model": "groq_model",
    "groq_dusunme": "groq_reasoning_effort",
    "groq_anahtar": "groq_api_key",
    "ollama_model": "ollama_model",
    "ollama_adres": "ollama_url",
    "ollama_baglam": "ollama_context",
}


def apply_settings(body: dict) -> None:
    """Tarayıcıdan gelen ayarları denetleyip llm.configure()'a verir. Hatada ValueError."""
    global _key_from_ui
    unknown = set(body) - set(SETTING_NAMES)
    if unknown:
        raise ValueError(f"Bilinmeyen ayar: {', '.join(sorted(unknown))}")
    changes = {}
    for name, value in body.items():
        if name == "ollama_baglam":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("Ollama bağlam boyu tam sayı olmalı.")
        elif not isinstance(value, str) or len(value) > 500:
            raise ValueError(f"{name} metin olmalı.")
        changes[SETTING_NAMES[name]] = value
    if "groq_api_key" in changes and not changes["groq_api_key"].strip():
        raise ValueError("Boş anahtar kaydedilemez.")
    llm.configure(**changes)
    if "groq_api_key" in changes:
        _key_from_ui = True


def gigabytes(size) -> str | None:
    if not isinstance(size, (int, float)) or size <= 0:
        return None
    return f"{size / 1e9:.1f} GB".replace(".", ",")


def ollama_models() -> dict:
    """Ollama'da indirilmiş modeller (GET /api/tags)."""
    url = llm.OLLAMA_URL
    try:
        response = httpx2.get(f"{url}/api/tags", timeout=5)
    except httpx2.ConnectError:
        return {"modeller": [], "hata": f"Ollama'ya bağlanılamadı ({url}). Terminalde: ollama serve"}
    except httpx2.HTTPError as exc:
        return {"modeller": [], "hata": f"Ollama cevap vermedi ({url}): {exc}"}
    try:
        if response.status_code != 200:
            raise ValueError(f"durum kodu {response.status_code}")
        models = response.json()["models"] or []
        items = []
        for model in models:
            name = model.get("name") or model.get("model")
            if not name or "embed" in name:   # gömme modelleri sohbet edemez
                continue
            details = model.get("details") or {}
            info = [details.get("parameter_size"), details.get("quantization_level"),
                    gigabytes(model.get("size"))]
            items.append({"ad": name, "bilgi": ", ".join(str(x) for x in info if x)})
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"modeller": [], "hata": f"{url} bir Ollama sunucusu gibi cevap vermedi ({exc})."}
    return {"modeller": sorted(items, key=lambda item: item["ad"]), "hata": None}


def suggested_groq_models() -> list[dict]:
    names = dict.fromkeys([llm.GROQ_MODEL, *SUGGESTED_GROQ_MODELS])
    return [{"ad": name, "bilgi": "öneri"} for name in names]


def groq_models() -> dict:
    """Groq'taki sohbet modelleri (GET /models). Token harcamaz."""
    key = groq_key()
    if not key:
        return {"modeller": suggested_groq_models(),
                "hata": "Groq API anahtarı yok. Anahtarı arayüzden gir ya da .env dosyasına yaz."}
    try:
        response = httpx2.get(GROQ_MODELS_URL, headers={"Authorization": f"Bearer {key}"},
                              timeout=8)
    except httpx2.HTTPError as exc:
        return {"modeller": suggested_groq_models(), "hata": f"Groq'a ulaşılamadı: {exc}"}
    if response.status_code == 401:
        return {"modeller": suggested_groq_models(), "hata": "Groq API anahtarı geçersiz (401)."}
    if response.status_code != 200:
        return {"modeller": suggested_groq_models(),
                "hata": f"Groq model listesi alınamadı (durum kodu {response.status_code})."}
    try:
        items = []
        for model in response.json()["data"]:
            name = model["id"]
            if model.get("active") is False or any(word in name.lower() for word in NOT_CHAT):
                continue
            context = model.get("context_window")
            info = f"{context:,} token bağlam".replace(",", ".") if isinstance(context, int) else ""
            items.append({"ad": name, "bilgi": info})
    except (ValueError, KeyError, TypeError) as exc:
        return {"modeller": suggested_groq_models(), "hata": f"Groq model listesi okunamadı: {exc}"}
    return {"modeller": sorted(items, key=lambda item: item["ad"]), "hata": None}


def check_connection() -> dict:
    """Seçili sağlayıcıya ulaşılıyor mu, model var mı? Cevap ürettirmez, kota harcamaz."""
    if llm.PROVIDER == "ollama":
        listing = ollama_models()
        if listing["hata"]:
            return {"tamam": False, "mesaj": listing["hata"]}
        names = {item["ad"] for item in listing["modeller"]}
        model = llm.OLLAMA_MODEL
        if model not in names and f"{model}:latest" not in names:
            return {"tamam": False,
                    "mesaj": f"Ollama çalışıyor ama {model} modeli yok. İndir: ollama pull {model}"}
        return {"tamam": True, "mesaj": f"Ollama hazır: {model}"}
    if llm.PROVIDER == "groq":
        listing = groq_models()
        if listing["hata"]:
            return {"tamam": False, "mesaj": listing["hata"]}
        if llm.GROQ_MODEL not in {item["ad"] for item in listing["modeller"]}:
            return {"tamam": False,
                    "mesaj": f"Anahtar geçerli ama Groq'ta {llm.GROQ_MODEL} adında bir sohbet modeli yok."}
        return {"tamam": True, "mesaj": f"Groq hazır: {llm.GROQ_MODEL}"}
    return {"tamam": False, "mesaj": f"Bilinmeyen sağlayıcı: {llm.PROVIDER}"}


# --------------------------------------------------------------------------
# Sayfanın ilk açılışta istediği bilgiler
# --------------------------------------------------------------------------
def lab_view() -> dict:
    return {
        "pipet": lab.PIPETTE,
        "masa": {str(slot): item for slot, item in lab.DECK.items()},
        "kuyu_siniri": lab.PLATE_WELL_MAX_UL,
        "goz_siniri": lab.RESERVOIR_WELL_MAX_UL,
        "reaktifler": lab.REAGENTS,
        "onay_etiketleri": lab.APPROVAL_LABELS,
        "esikler": {"toplam_ul": lab.MAX_TOTAL_REAGENT_UL, "uc": lab.MAX_TIPS,
                    "sicaklik_c": lab.MAX_TEMPERATURE_C},
        "max_deneme": lab.MAX_FIX_ATTEMPTS,
        "max_yeniden_plan": lab.MAX_REPLANS,
        "nihai_onay": lab.FINAL_RUN_REQUIRES_APPROVAL,
        "kritik_islemler": [list(row) for row in rules.critical_operations(lab)],
    }


def examples() -> list[dict]:
    items = [{"id": "", "talimat": "Kaba 50 µL sıvı koy", "kritik": False}]
    try:
        experiments = json.loads(EXPERIMENTS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        experiments = []
    for experiment in experiments:
        if isinstance(experiment, dict) and experiment.get("talimat"):
            items.append({"id": str(experiment.get("id", "")), "talimat": experiment["talimat"],
                          "kritik": bool(experiment.get("kritik_onay_beklenir"))})
    return items


def overview() -> dict:
    with _jobs_lock:
        jobs = list(_jobs.values())
    active = next((job for job in jobs if job.active), None)
    return {
        "ayarlar": settings_view(),
        "kosullar": [{"ad": name, "baslik": item["ad"], "rag": item["rag"],
                      "fiziksel": item["fiziksel"], "dogrulayici": item["dogrulayici"]}
                     for name, item in CONDITIONS.items()],
        "varsayilan_kosul": DEFAULT,
        "laboratuvar": lab_view(),
        "ornekler": examples(),
        "rag_indeksi": INDEX_PATH.exists(),
        "aktif_is": active.id if active else None,
        "isler": [job.summary() for job in reversed(jobs)],
    }


def start_job(talimat: str, kosul: str) -> Job:
    """Yeni çalıştırmayı başlatır. Başka bir çalıştırma sürüyorsa RuntimeError."""
    with _jobs_lock:
        if any(job.active for job in _jobs.values()):
            raise RuntimeError("Bir çalıştırma sürüyor. Bitmesini bekle ya da durdur.")
        job = Job(talimat, kosul)
        _jobs[job.id] = job
        finished = [key for key, old in _jobs.items() if not old.active]
        for key in finished[: max(0, len(_jobs) - KEEP_JOBS)]:
            del _jobs[key]
    # daemon: arayüz kapatılınca (Ctrl+C) yarım iş programı açık tutmasın.
    threading.Thread(target=job.run, name=f"is-{job.id}", daemon=True).start()
    print(f"[arayüz] {job.id} başladı: {talimat[:60]!r} ({job.model}, {kosul})")
    return job


def any_active() -> bool:
    with _jobs_lock:
        return any(job.active for job in _jobs.values())


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "AgenticLab"

    def log_message(self, format, *args):  # her yoklamayı terminale yazma
        pass

    # Yanıtlar ------------------------------------------------------------
    def send_body(self, status: int, body: bytes, content_type: str, extra=()) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass   # sekme kapandı; önemli değil

    def send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_body(status, body, "application/json; charset=utf-8")

    def send_static(self, name: str) -> None:
        path = STATIC_DIR / name
        # Yalnızca static klasörünün kendi dosyaları ("../" ya da alt klasör yok).
        if "/" in name or "\\" in name or path.suffix not in CONTENT_TYPES or not path.is_file():
            self.send_json(404, {"hata": "Bulunamadı."})
            return
        extra = [("Content-Security-Policy", PAGE_POLICY), ("X-Frame-Options", "DENY")]
        self.send_body(200, path.read_bytes(), CONTENT_TYPES[path.suffix], extra)

    # Denetimler ----------------------------------------------------------
    def allowed_host(self) -> bool:
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").lower()
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}:
            self.send_json(403, {"hata": "Arayüze yalnızca bu bilgisayardan erişilebilir."})
            return False
        return True

    def allowed_post(self) -> bool:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        origin = (self.headers.get("Origin") or "").lower()
        host = (self.headers.get("Host") or "").lower()
        if content_type != "application/json" or (origin and origin != f"http://{host}"):
            self.send_json(403, {"hata": "İstek reddedildi: yalnızca arayüz sayfası gönderebilir."})
            return False
        return True

    def read_json(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY_BYTES:
            self.send_json(413, {"hata": "İstek çok büyük."})
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
        if not isinstance(data, dict):
            self.send_json(400, {"hata": "İstek gövdesi bir JSON nesnesi olmalı."})
            return None
        return data

    # Yollar ----------------------------------------------------------------
    def do_GET(self) -> None:
        if not self.allowed_host():
            return
        url = urlsplit(self.path)
        if url.path in ("/", "/index.html"):
            self.send_static("index.html")
        elif url.path.startswith("/static/"):
            self.send_static(url.path[len("/static/"):])
        elif url.path == "/api/durum":
            self.send_json(200, overview())
        elif url.path == "/api/modeller":
            provider = (parse_qs(url.query).get("saglayici") or [""])[0]
            if provider == "ollama":
                self.send_json(200, ollama_models())
            elif provider == "groq":
                self.send_json(200, groq_models())
            else:
                self.send_json(400, {"hata": "saglayici ollama ya da groq olmalı."})
        else:
            match = JOB_PATH.fullmatch(url.path)
            job = _jobs.get(match.group(1)) if match and not match.group(2) else None
            if job is None:
                self.send_json(404, {"hata": "Çalıştırma bulunamadı (arayüz yeniden başlatılmış olabilir)."})
            else:
                self.send_json(200, job.to_json())

    def do_POST(self) -> None:
        if not self.allowed_host() or not self.allowed_post():
            return
        body = self.read_json()
        if body is None:
            return
        path = urlsplit(self.path).path
        if path == "/api/ayarlar":
            self.post_settings(body)
        elif path == "/api/dene":
            self.send_json(200, check_connection())
        elif path == "/api/calistir":
            self.post_run(body)
        else:
            match = JOB_PATH.fullmatch(path)
            job = _jobs.get(match.group(1)) if match and match.group(2) else None
            if job is None:
                self.send_json(404, {"hata": "Çalıştırma bulunamadı."})
            elif match.group(2) == "durdur":
                job.stop()
                self.send_json(200, job.to_json())
            elif not isinstance(body.get("onay"), bool):
                self.send_json(400, {"hata": "onay true ya da false olmalı."})
            elif not job.answer(body["onay"]):
                self.send_json(409, {"hata": "Bu çalıştırma şu an onay beklemiyor."})
            else:
                self.send_json(200, job.to_json())

    def post_settings(self, body: dict) -> None:
        # Kilit altında: ayar değişirken aynı anda bir çalıştırma başlamasın.
        with _jobs_lock:
            if any(job.active for job in _jobs.values()):
                self.send_json(409, {"hata": "Çalıştırma sürerken dil modeli değiştirilemez."})
                return
            try:
                apply_settings(body)
            except ValueError as exc:
                self.send_json(400, {"hata": str(exc)})
                return
        print(f"[arayüz] dil modeli: {llm.model_name()}")
        self.send_json(200, {"ayarlar": settings_view()})

    def post_run(self, body: dict) -> None:
        talimat = body.get("talimat")
        kosul = body.get("kosul", DEFAULT)
        if not isinstance(talimat, str) or not talimat.strip():
            self.send_json(400, {"hata": "Talimat boş olamaz."})
        elif len(talimat) > MAX_INSTRUCTION_CHARS:
            self.send_json(400, {"hata": f"Talimat en fazla {MAX_INSTRUCTION_CHARS} karakter olabilir."})
        elif kosul not in CONDITIONS:
            self.send_json(400, {"hata": f"Bilinmeyen koşul: {kosul}"})
        else:
            try:
                job = start_job(talimat.strip(), kosul)
            except RuntimeError as exc:
                self.send_json(409, {"hata": str(exc)})
                return
            self.send_json(200, job.to_json())


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows'ta SO_REUSEADDR, başka bir programın kullandığı portu da paylaştırır;
    # o zaman "port dolu" hatası alınmaz, istekler rastgele programa gider.
    allow_reuse_address = os.name != "nt"


def make_server(port: int | None = None) -> Server:
    """port verilmezse 8000'den başlayıp boş ilk portu kullanır. 0: işletim sistemi seçer."""
    ports = [port] if port is not None else range(DEFAULT_PORT, DEFAULT_PORT + 20)
    last_error = None
    for candidate in ports:
        try:
            return Server(("127.0.0.1", candidate), Handler)
        except OSError as exc:
            last_error = exc
    raise SystemExit(f"Port açılamadı ({last_error}). Başka bir port dene: python arayuz.py --port 8123")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # Windows'ta Türkçe karakterler bozulmasın
    parser = argparse.ArgumentParser(description="Agentic Lab web arayüzü")
    parser.add_argument("--port", type=int, help=f"varsayılan {DEFAULT_PORT} (doluysa sonraki boş port)")
    parser.add_argument("--tarayici-acma", action="store_true", help="tarayıcıyı kendiliğinden açma")
    args = parser.parse_args(argv)

    server = make_server(args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"Agentic Lab arayüzü: {url}")
    print(f"Dil modeli: {llm.model_name()} (arayüzden değiştirilebilir)")
    if not INDEX_PATH.exists():
        print("Uyarı: RAG indeksi yok. Kurmak için: python -m rag.build_index")
    print("Kapatmak için bu pencerede Ctrl+C.")
    if not args.tarayici_acma:
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArayüz kapatıldı.")
    finally:
        server.server_close()
    return 0
