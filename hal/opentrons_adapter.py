"""
hal/opentrons_adapter.py - LabDevice sözleşmesinin Opentrons simülatörü karşılığı.

Akış:  kod (metin) -> geçici dosya -> opentrons.simulate -> çıktı -> RunResult

Neden simülatörü AYRI bir Python sürecinde (subprocess) çalıştırıyoruz?
Çalıştıracağımız kodu LLM yazacak. Aynı süreçte çalıştırsaydık:
  - sonsuz döngü yazarsa bizim programımız da sonsuza kadar beklerdi,
  - sys.exit() yazarsa bizim programımız da kapanabilirdi.
Ayrı süreçte en kötü ihtimalle o süreç ölür, biz hatayı raporlarız.

DİKKAT: Ayrı süreç bir güvenlik kafesi (sandbox) DEĞİLDİR. Bu yüzden kod önce
safety/code_check.py'den geçer ve gizli anahtarlar sürece verilmez.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import lab_config as lab
from hal.base import LabDevice, RunResult
from safety.code_check import check_code


# Hata satırı örnekleri:
#   "NameError [line 34]: name 'x' is not defined"
#   "opentrons.protocols.types.MalformedPythonProtocolError: No function ..."
ERROR_PATTERN = re.compile(r"^[\w.]+(?: \[line \d+\])?:(?: |$)")


# Runlog satırı örneği:
#   "Aspirating 50.0 uL from A1 of NEST 12 Well Reservoir 15 mL on slot 3 at 92.86 uL/sec"
# aspirate(..., end_location=...) sıvıyı çekerken hareket eder; satırın sonuna
# " while moving to A1 of NEST ... on slot 3" eklenir (değerlendirmede görüldü).
# Kalıplar satırın TAMAMINI ister: protocol.comment("Dispensing acid into wells")
# gibi bir yorum da aynı listeye düşer ve gerçek işlem sanılmamalıdır.
# (\d+(?:\.\d+)?) -> tam ya da ondalıklı sayı; parantez içi "yakalanan" kısımdır.
LIQUID_PATTERN = re.compile(
    r"^(Aspirating|Dispensing) (\d+(?:\.\d+)?) uL (?:from|into) (.+) at [\d.]+ uL/sec"
    r"(?: while moving to (.+))?$"
)
# Gerçek işleme çok benzeyen ama sonu farklı satır: sessizce atlamak yerine hata verelim.
LIQUID_LIKE_PATTERN = re.compile(r"^(?:Aspirating|Dispensing) [\d.]+ uL (?:from|into) .+ on slot \d+")
PICK_UP_PATTERN = re.compile(r"^Picking up tip from .+ on slot \d+$")
DROP_PATTERN = re.compile(r"^Dropping tip into .+ on slot \d+$")
BLOW_OUT_PATTERN = re.compile(r"^Blowing out (?:at|into) (.+ on slot \d+)$")
AIR_GAP_PATTERN = re.compile(r"^Air gap of [\d.]+ uL$")
MIX_PATTERN = re.compile(r"^Mixing \d+ times with a volume of [\d.]+ ul$")
# "A1 of <labware adı> on slot 3"
PLACE_PATTERN = re.compile(r"^(\w+) of .+ on slot (\d+)$")

# Adında bunlardan biri geçen ortam değişkenleri (GROQ_API_KEY ...) LLM'in
# yazdığı koda verilmez.
SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


class OpentronsSimulator(LabDevice):
    """Protokolü gerçek robot yerine Opentrons simülatöründe çalıştırır."""

    def __init__(self, timeout_s: float = 60):
        # Normal bir simülasyon 2-3 saniye sürer; 60 saniye rahat bir üst sınır.
        self.timeout_s = timeout_s

    def run(self, protocol_code: str) -> RunResult:
        problem = check_code(protocol_code)
        if problem:
            return RunResult(success=False, error=problem)  # hiç çalıştırılmadı

        try:
            process = self._simulate(protocol_code)
        except subprocess.TimeoutExpired:
            return RunResult(
                success=False,
                error=f"Zaman aşımı: simülasyon {self.timeout_s} saniyede bitmedi "
                "(sonsuz döngü olabilir).",
            )
        except (OSError, UnicodeError) as exc:
            # Dosya yazılamadı ya da süreç başlatılamadı. Yine de çökmüyoruz.
            return RunResult(success=False, error=f"Simülatör başlatılamadı: {exc}")

        # returncode: 0 = sorunsuz bitti, başka bir sayı = hata.
        if process.returncode != 0:
            return RunResult(success=False, error=_extract_error(process.stderr))

        # Baştaki sekmeleri (\t) koruyoruz: alt adımları gösteriyorlar.
        log = [line for line in process.stdout.splitlines() if line.strip()]

        try:
            operations = parse_operations(log)
        except ValueError:
            operations = None  # güvenlik denetimi bunu "okunamadı" diye bildirir

        # Boş run() ya da yalnızca print()/comment() içeren kod da "hatasız" biter.
        if operations == []:
            return RunResult(
                success=False,
                log=log,
                error="Protokol hatasız bitti ama hiçbir robot adımı (uç alma, çekme, "
                "boşaltma) üretmedi. run() boş ya da yarım olabilir.",
            )
        return RunResult(success=True, log=log, operations=operations)

    def _simulate(self, protocol_code: str) -> subprocess.CompletedProcess:
        """Kodu geçici klasöre yazar ve simülatörü ayrı süreçte çalıştırır."""
        # "with" bloğu bitince geçici klasör silinir (hata çıksa bile).
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "protocol.py"
            path.write_text(protocol_code, encoding="utf-8")

            return subprocess.run(
                # sys.executable = şu an çalışan Python, yani venv'deki Python.
                [sys.executable, "-m", "opentrons.simulate", path.name],
                cwd=folder,                # proje klasöründe değil, orada çalış
                capture_output=True,       # stdout ve stderr'i bize ver
                text=True,                 # bayt yerine metin olarak
                encoding="utf-8",
                errors="replace",          # çözülemeyen karakter çökertmesin
                # Windows'ta Türkçe karakter ve "µ" için UTF-8 zorunlu.
                env={**_safe_environment(), "PYTHONUTF8": "1"},
                stdin=subprocess.DEVNULL,  # kod input() çağırırsa takılmasın
                timeout=self.timeout_s,
            )


# Alt çizgiyle başlayan isimler: "bu dosyaya özel, dışarıdan kullanma".
def _safe_environment() -> dict[str, str]:
    """Gizli anahtarlar çıkarılmış ortam değişkenleri."""
    return {
        name: value
        for name, value in os.environ.items()
        if not any(word in name.upper() for word in SECRET_WORDS)
    }


def parse_operations(log: list[str]) -> list[dict]:
    """Runlog'u cihazdan bağımsız işlem listesine çevirir.

    {"op": "cek", "yer": "reservoir A1", "ul": 50.0, "karistirma": False} gibi.
    op: uc_al, uc_birak, cek, bosalt, ufle, hava. Sıvı satırına benzeyen ama
    tanınmayan satırda ValueError fırlatır: sessizce atlamak yanlış sonuç verirdi.
    """
    operations = []
    air_indent = None   # "Air gap of 20 uL" satırının girintisi; altındaki çekiş havadır
    mix_indent = None   # "Mixing ..." satırının girintisi; altındakiler karıştırmadır
    for line in log:
        text = line.strip()
        indent = len(line) - len(line.lstrip())
        if mix_indent is not None and indent <= mix_indent:
            mix_indent = None
        is_air = air_indent is not None and indent > air_indent
        air_indent = None  # yalnızca hemen sonraki satır için geçerli

        liquid = LIQUID_PATTERN.match(text)
        blow_out = BLOW_OUT_PATTERN.match(text)
        if liquid:
            volume, place = float(liquid.group(2)), liquid.group(3)
            # Aynı kuyunun içinde hareket ederek çekmek sıradan bir çekmedir. Başka bir
            # yere giderken çekiyorsa sıvının nereden alındığı belirsizdir: okunamadı say.
            if liquid.group(4) is not None and _place(liquid.group(4)) != _place(place):
                raise ValueError(f"tanınmayan satır: {text}")
            if liquid.group(1) == "Dispensing":
                operations.append({"op": "bosalt", "yer": _place(place), "ul": volume})
            elif is_air:
                operations.append({"op": "hava", "ul": volume})
            else:
                operations.append(
                    {
                        "op": "cek",
                        "yer": _place(place),
                        "ul": volume,
                        "karistirma": mix_indent is not None,
                    }
                )
        elif LIQUID_LIKE_PATTERN.match(text):
            raise ValueError(f"tanınmayan satır: {text}")
        elif blow_out:
            operations.append({"op": "ufle", "yer": _place(blow_out.group(1))})
        elif PICK_UP_PATTERN.match(text):
            operations.append({"op": "uc_al"})
        elif DROP_PATTERN.match(text):
            operations.append({"op": "uc_birak"})
        elif AIR_GAP_PATTERN.match(text):
            air_indent = indent
        elif MIX_PATTERN.match(text):
            mix_indent = indent
    return operations


def _place(text: str) -> str:
    """"A1 of Corning ... on slot 2" -> "plate A1"; çöp kutusu -> "cop"."""
    if text.startswith("Trash Bin"):
        return "cop"
    match = PLACE_PATTERN.match(text)
    if not match or int(match.group(2)) not in lab.DECK:
        raise ValueError(f"tanınmayan konum: {text}")
    return f"{lab.DECK[int(match.group(2))]['role']} {match.group(1)}"


def _extract_error(stderr: str) -> str:
    """Uzun hata çıktısından ajana yarayacak kısmı seçer.

    stderr'de önce ilgisiz uyarılar ("Deck calibration not found." gibi), bazen
    de uzun bir Traceback bulunur. Son Traceback'ten sonraki ilk hata satırından
    başlayıp sona kadar alırız (hata mesajı birkaç satır sürebilir).
    """
    # Boş satırları ve satır sonlarındaki boşlukları at.
    lines = [line.rstrip() for line in stderr.splitlines() if line.strip()]

    start = 0
    for i, line in enumerate(lines):
        if line.startswith("Traceback"):
            start = i

    for i in range(start, len(lines)):
        if ERROR_PATTERN.match(lines[i]):
            return "\n".join(lines[i:])

    # Tanımadığımız bir biçim (örn. sys.exit(3)): bilgi kaybetmemek için son
    # satırları ver, ama uyarıların asıl hata sanılmaması için bunu belirt.
    return "Süreç tanınan bir hata mesajı vermeden durdu. Son çıktı:\n" + "\n".join(
        lines[-15:]
    )
