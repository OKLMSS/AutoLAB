"""
hal/base.py - Cihazdan bağımsız arayüz ("sözleşme").

Ajanlar Opentrons'u tanımaz; sadece şunu bilir: "Elimde bir LabDevice var,
run(kod) dersem bana bir RunResult döner." Yarın başka bir cihaz gelirse yeni
bir adaptör yazılır, ajanların kodu değişmez.

Bu dosyada bilerek hiçbir opentrons import'u yok.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


# @dataclass, __init__ ve __repr__ metotlarını bizim yerimize yazar.
@dataclass
class RunResult:
    """Bir protokol çalıştırmasının sonucu (hangi cihaz olursa olsun aynı biçim)."""

    success: bool

    # Listelerde "= []" yazılamaz: o tek liste bütün nesneler arasında paylaşılırdı.
    # default_factory=list her nesneye yeni, boş bir liste verir.
    log: list[str] = field(default_factory=list)

    # "str | None": hata varsa metin, yoksa None.
    error: str | None = None

    # Her sıvı çekme (aspirate) işleminin hacmi, µL, çalışma sırasıyla. Karıştırmalar
    # dahildir, hava boşlukları (air gap) değildir.
    aspirate_volumes: list[float] = field(default_factory=list)

    # Yapılan işlemler, cihazdan bağımsız biçimde (güvenlik denetimi ve puanlama için).
    # None = adaptör adımları okuyamadı; "hiç işlem yok" demek DEĞİLDİR.
    operations: list[dict] | None = None


# ABC = Abstract Base Class (soyut temel sınıf): doğrudan nesnesi üretilemez,
# yalnızca miras alınır.
class LabDevice(ABC):
    """Her laboratuvar cihazı adaptörünün uyması gereken sözleşme."""

    # Alt sınıf run() yazmayı unutursa, nesne üretilirken TypeError alır.
    @abstractmethod
    def run(self, protocol_code: str) -> RunResult:
        """Protokol kodunu çalıştırır.

        Sözleşme: protokol hatalıysa exception FIRLATMAZ;
        success=False ve error=<açıklama> olan bir RunResult döndürür.
        """
