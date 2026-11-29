"""
agents/supervisor.py - Yürütücü ajanın çalıştıran yarısı: kodu cihazda çalıştırır,
sonucu state'e yazar.

Bu düğüm LLM ÇAĞIRMAZ: kodun çalışıp çalışmadığına karar veren şey model değil,
simülatör ve fiziksel denetimdir. Cihazı da tanımaz; yalnızca LabDevice
sözleşmesini bilir.
"""

import lab_config as lab
from hal.base import LabDevice
from safety import rules
from safety.physical import check_physical


def supervisor_node(state: dict, device: LabDevice) -> dict:
    """Düğüm: kod -> run_result, hata, deneme_sayisi, run_ihlalleri."""
    result = device.run(state["kod"])
    state["run_result"] = result
    state["hata"] = result.error  # başarılıysa None
    state["deneme_sayisi"] += 1
    state["run_ihlalleri"] = []
    if not result.success:
        return state

    # Simülatör taşan kuyuyu ya da boş kuyudan çekmeyi hata saymaz; biz sayarız.
    # Hata metni Kodlayıcıya gider, böylece kod bir sonraki denemede düzeltilir.
    # operations None = log okunamadı; o durumu check_run "okunamadi" diye bildirir.
    problems = check_physical(result.operations) if result.operations is not None else []
    if problems:
        state["hata"] = "Fiziksel hata (simülatör bunu hata saymadı): " + "; ".join(problems)
        return state

    # Plan onaylanmış olabilir ama kod başka bir şey yapıyor olabilir.
    state["run_ihlalleri"] = rules.check_run(result.operations, lab)
    return state
