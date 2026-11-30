# Agentic Lab

Doğal dildeki bir laboratuvar talimatını ("Kaba 50 µL sıvı koy") Opentrons OT-2 protokolüne
çeviren ve simülatörde çalıştıran sistem. Dil modeli (LLM), doküman araması (RAG) ve ajanlar
tek bir akışta birlikte çalışır:

```
Kullanıcı ─talimat─▶ Ana ajan ──plan + "şunu, şu dosyalarda ara"──▶ RAG Doğrulayıcı
                        ▲                                               │ rapor
                        └──── uygun değil (bir kez): gerekçeyle ────────┤
                                                                        ▼
                                              Ana ajan: "görev onaylandı, başla"
                                                                        ▼
Kullanıcı ◀── "tamamlandı" ya da "olmadı, şu sebeple" ── Ana ajan ◀── Yürütücü
                                                                  (kodu yazar, simülatörde dener,
                                                                   hatada en fazla 3 kez düzeltir)
```

- **Ana ajan:** Talimatı plana çevirir ve RAG'a ne arayacağını söyler: neyi doğrulasın, hangi
  İngilizce metinle, hangi doküman dosyalarında. RAG raporu uygunsa görevi Yürütücüye verir;
  uygun değilse planı gerekçeyle bir kez yeniden yapar. Sonunda kullanıcıya sonucu bildirir;
  başarısızsa nedenini açıklar.
- **RAG Doğrulayıcı:** Ana ajanın seçtiği dosyalarda arar ve planı talimata, lab verisine
  (`lab_config.py`) ve dokümana göre kod yazılmadan önce doğrular. Belirsiz ayrıntılar için
  yapılan varsayımları ("kap = plate A1", "sıvı = su") raporuna yazar.
- **Yürütücü:** Kodu yazar ve simülatörde çalıştırır. Simülatörün hata saymadığı fiziksel
  sorunları (kuyu taşması, boş kuyudan çekme) da hata sayar ve kodu düzeltir.
- **İnsan onayı:** Yalnızca kritik işlemde istenir (tehlikeli/pahalı reaktif, 5 mL, 48 uç,
  70 °C sınırları). Sıradan görevlerde soru sorulmaz. Bu yalnızca simülatör için uygundur:
  gerçek robota geçilirse `lab_config.py` içinde `FINAL_RUN_REQUIRES_APPROVAL = True` yapılmalı.

## Kurulum (Windows)

Python 3.11 veya 3.12 gerekir (3.10 ve 3.15 ile kurulamıyor; nedeni `requirements.txt` içinde).

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env          (sonra .env içine Groq API anahtarını yazın)
python -m rag.build_index       (RAG indeksini bir kez kurar)
```

## Çalıştırma

| Komut | Ne yapar | LLM isteği |
|---|---|---|
| `python main.py "talimat"` | Birleşik sistem | başarıda 3 |
| `python run_eval.py` | 5 test × 3 tekrar = 15 koşu; kaldığı yerden devam eder | koşu başına 3+ |
| `python eval_report.py` | `results/` içinde özet tablo ve grafikler | yok |
| `python -m unittest tests.test_offline` | Çevrimdışı testler (sahte LLM) | yok |

Dil modeli `.env`'deki `LLM_PROVIDER` ile seçilir: `groq` (varsayılan kurulum), `gemini` ya da
`ollama` (yerel model). Model adı `GROQ_MODEL` / `GEMINI_MODEL` / `OLLAMA_MODEL` ile
değiştirilebilir. Tek bir komut için PowerShell'de:

```
$env:LLM_PROVIDER="ollama"; python main.py "Kaba 50 µL sıvı koy"
```

Yerel model (varsayılan `qwen3.5:9b`, 12 GB ekran kartında çalışır) kota ve bekleme olmadan
hızlı deneme ve hata ayıklama içindir; önce `ollama serve` çalışmalıdır. Groq'ta dakikalık sınıra
takılınca program bekleyip yeniden dener. Gemini'nin ücretsiz kotası günde 20 istek olduğu
için `run_eval.py` Gemini'de en fazla 20 istek harcar ve ertesi gün kaldığı yerden devam eder.
Bütün koşular aynı modelle yapılmalıdır; farklı modelle ölçülmüş sonuç varsa program durur.
Onay kayıtları ve değerlendirme sonuçları `results/` klasörüne yazılır.

## Klasörler

| Yol | İçerik |
|---|---|
| `lab_config.py` | Lab düzeni, reaktifler ve güvenlik eşikleri (tek doğruluk kaynağı) |
| `llm.py` | Dil modeline açılan tek kapı |
| `state.py`, `orchestrator.py` | Ajanların ortak durumu ve akışı |
| `agents/` | Ana ajan (`planner.py`, `manager.py`), RAG Doğrulayıcı (`rag_checker.py`), Yürütücü (`coder.py`, `supervisor.py`) |
| `safety/` | Kod taraması, güvenlik kuralları, fiziksel denetim, insan onayı |
| `hal/` | Cihaz soyutlama katmanı (Opentrons adaptörü) |
| `rag/` | Opentrons dokümanları (kaynak ve lisans: `rag/docs/KAYNAK.md`), indeks kurucu ve arama |
| `tests/` | Test seti (`experiments.json`), puanlayıcı, çevrimdışı testler |
