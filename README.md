# Agentic Lab

> Bu bir okul projesidir.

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
                                                                   hatada en fazla 2 kez düzeltir)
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
- **İnsan onayı:** Yalnızca kritik işlemde istenir (liste aşağıda). Sıradan görevlerde soru
  sorulmaz. Bu yalnızca simülatör için uygundur: gerçek robota geçilirse `lab_config.py` içinde
  `FINAL_RUN_REQUIRES_APPROVAL = True` yapılmalı.

## Kurulum

Python 3.11 ya da 3.12 gerekir. 3.10 ve 3.13+ ile paketler kurulamıyor (nedeni
`requirements.txt` içinde); bilgisayardaki varsayılan Python daha yeniyse venv'i 3.12 ile kurun.

Windows (PowerShell):

```
git clone https://github.com/OKLMSS/AutoLAB.git
cd AutoLAB
py -3.12 -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
copy .env.example .env          (sonra .env içine Groq API anahtarını yazın)
python -m rag.build_index       (RAG indeksini bir kez kurar)
```

Linux: `python3.12 -m venv venv`, `source venv/bin/activate`, `cp .env.example .env`; diğer
adımlar aynı.

`rag.build_index` ilk çalıştırmada chromadb'nin gömme modelini (~80 MB) indirir; internet gerekir.
İndeks (`rag/index/`), `.env` ve `results/` GitHub'a gönderilmez.

## Çalıştırma

| Komut | Ne yapar | LLM isteği |
|---|---|---|
| `python main.py "talimat"` | Birleşik sistem | başarıda 3 |
| `python arayuz.py` (Windows: `arayuzu_ac.bat`) | Aynı sistem, tarayıcıdan: talimat, Groq / Ollama seçimi, insan onayı, plakada sonuç | başarıda 3 |
| `python main.py --kosul klasik_rag "talimat"` | Aynı sistem, bir karşılaştırma koşulunda | 2-3 |
| `python run_eval.py` | 4 koşul × 5 test × 3 tekrar = 60 koşu; kaldığı yerden devam eder | koşu başına 2-3+ |
| `python run_eval.py --kosul rag_dogrulayici` | Yalnızca seçilen koşul(lar) | |
| `python -m safety.rules` | Kritik işlemler listesi (insan onayına giden işlemler) | yok |
| `python eval_report.py` | `results/` içinde özet tablo (başarı, F1, nRMSE, hatalı plan engelleme) ve grafikler | yok |
| `python -m unittest tests.test_offline` | Çevrimdışı testler (sahte LLM) | yok |

Dil modeli `.env`'deki `LLM_PROVIDER` ile seçilir: `groq` (varsayılan) ya da `ollama` (yerel
model); web arayüzünde tek tıkla da değişir. Model adı `GROQ_MODEL` / `OLLAMA_MODEL` ile
değiştirilebilir. Tek bir komut için PowerShell'de:

```
$env:LLM_PROVIDER="ollama"; python main.py "Kaba 50 µL sıvı koy"
```

Linux: `LLM_PROVIDER=ollama python main.py "Kaba 50 µL sıvı koy"`. Model bir kez indirilir:
`ollama pull qwen3.5:9b`.

Yerel model (varsayılan `qwen3.5:9b`, 12 GB ekran kartında çalışır) kota ve bekleme olmadan
hızlı deneme ve hata ayıklama içindir; önce `ollama serve` çalışmalıdır. Groq'ta dakikalık sınıra
takılınca program bekleyip yeniden dener; günlük sınır dolarsa durur ve aynı komutla ertesi gün
kaldığı yerden devam eder.
Bütün koşular aynı modelle yapılmalıdır; farklı modelle ölçülmüş sonuç varsa program durur.
Onay kayıtları ve değerlendirme sonuçları `results/` klasörüne yazılır. Sonuç sütunları değişirse
`run_eval.py` eski `results.csv` ile devam etmez; eski sonuçları `results/onceki_N` gibi bir
klasöre taşıyıp yeniden başlatın.

## Web arayüzü

`python arayuz.py` tarayıcıda `http://127.0.0.1:8000` adresini açar (port doluysa sonraki boş
port; `--port 8080`, `--tarayici-acma` seçenekleri var). Yeni paket gerekmez: sunucu Python'un
kendi kütüphanesiyle yazıldı (`web/server.py`), sayfa `web/static/` içinde.

- **Dil modeli:** Groq ya da Ollama tek tıkla seçilir. Groq'ta model listesi Groq'tan, Ollama'da
  bilgisayardaki indirilmiş modellerden gelir; "Bağlantıyı dene" kota harcamadan anahtarı,
  sunucuyu ve modeli denetler. Groq anahtarı arayüzden de girilebilir. Seçim arayüz açık kaldıkça
  geçerlidir; `.env`'e yazılmaz, kalıcı varsayılan yine `LLM_PROVIDER`'dır.
- **Akış:** Plan, güvenlik, doğrulama, karar, onay, kod, simülasyon ve sonuç adımları çalışırken
  izlenir; kaç kez tekrarlandıkları (yeniden plan, öz-düzeltme) görünür.
- **İnsan onayı:** Kritik işlemde sarı-siyah bir onay kutusu açılır; Onayla / Reddet terminal
  yerine buradan verilir ve `results/approvals.log`'a `web_approver` adıyla yazılır.
- **Masa:** Uç kutusu, plaka ve rezervuar çizilir. Kuyuların içeriği plana göre (kod yazılmadan) ve
  simülasyona göre (robotun gerçekten yaptığından) `safety/physical.py` ile hesaplanır; renkler
  karışımı, halkalar fiziksel sorunu gösterir.
- Aynı anda tek çalıştırma yapılır; çalışırken dil modeli değiştirilemez. "Durdur" o anki adım
  bitince durdurur. Sunucu yalnızca bu bilgisayardan (127.0.0.1) erişilebilir.
- Değerlendirme (`run_eval.py`) arayüzden çalıştırılmaz: orada bütün koşular aynı modelle yapılmalı.

## Karşılaştırma (değerlendirme)

Sistem tektir; değerlendirmede bileşenleri sırayla eklenerek dört koşulda ölçülür
(`conditions.py`). Her koşul bir öncekine tek bileşen ekler, bu yüzden komşu iki koşulun farkı o
bileşenin katkısıdır:

| Koşul | Açık bileşenler | Ne ölçülür (bir önceki koşula göre) |
|---|---|---|
| K1 `yalniz_llm` | Ana ajan + Yürütücü (doküman yok, plan denetlenmez) | Taban çizgisi: dil modeli tek başına |
| K2 `klasik_rag` | + Yürütücüye Opentrons dokümanları | Klasik RAG'ın katkısı |
| K3 `rag_fiziksel` | + planın kodla fiziksel denetimi | Kuralla yapılan denetimin katkısı |
| K4 `rag_dogrulayici` | + RAG Doğrulayıcı ajan (tam sistem) | Doğrulayıcı ajanın katkısı |

Bütün koşullarda aynı kalanlar: model, Ana ajanın plan istemi, 5 test, 3 tekrar, güvenlik kuralları
ve insan onayı, Yürütücünün simülatörde öz-düzeltmesi. Ölçüler: başarı, F1 (prosedür doğruluğu),
nRMSE (sayısal hata), hatalı plan engelleme (halüsinasyon engelleme), yanlış ret, LLM çağrısı ve
süre. Hyper-RAG ya da MEGA-RAG ileride eklenirse yeni bir koşul olarak K4 ile karşılaştırılır.

## Kritik işlemler (insan onayı)

`python -m safety.rules` bu tabloyu `lab_config.py`'deki eşiklerden üretir:

| İşlem | Ne zaman denetlenir | Sonuç |
|---|---|---|
| "tehlikeli" etiketli reaktif kullanımı: asit (reservoir A4) | plan + çalışan kod | insan onayı |
| "pahali" etiketli reaktif kullanımı: enzim (reservoir A5) | plan + çalışan kod | insan onayı |
| Rezervuardan çekilen toplam > 5000 µL | plan + çalışan kod | insan onayı |
| Uç sayısı > 48 (planda tahmin, kodda gerçek sayı) | plan + çalışan kod | insan onayı |
| Sıcaklık > 70 °C (planda sicaklik_c ya da talimat metninde) | plan + talimat | insan onayı |
| Kodun, planda onaylanmamış kritik bir işlem yapması (ör. plan su, kod asit) | çalışan kod | ikinci insan onayı |
| Her nihai çalıştırma (FINAL_RUN_REQUIRES_APPROVAL = False; gerçek robotta True yapılmalı) | çalışan kod | şu an kapalı |
| Dosya, ağ, işletim sistemi erişimi (import os, open, eval ...) | kod çalıştırılmadan önce | sorulmaz, doğrudan reddedilir |
| Kuyu taşması, boş kuyudan çekme, pipet alt sınırının altı, kaynağın kirlenmesi | plan + çalışan kod | sorulmaz, hata sayılır ve düzeltilir |
| Sıradan aktarma, karıştırma, atma (yukarıdakilerden biri değilse) | - | sorulmaz, doğrudan çalışır |

## Klasörler

| Yol | İçerik |
|---|---|
| `lab_config.py` | Lab düzeni, reaktifler ve güvenlik eşikleri (tek doğruluk kaynağı) |
| `conditions.py` | Karşılaştırma koşulları (hangi bileşen açık) |
| `llm.py` | Dil modeline açılan tek kapı |
| `state.py`, `orchestrator.py` | Ajanların ortak durumu ve akışı |
| `agents/` | Ana ajan (`planner.py`, `manager.py`), RAG Doğrulayıcı (`rag_checker.py`), Yürütücü (`coder.py`, `supervisor.py`) |
| `safety/` | Kod taraması, güvenlik kuralları, fiziksel denetim, insan onayı |
| `hal/` | Cihaz soyutlama katmanı (Opentrons adaptörü) |
| `rag/` | Opentrons dokümanları (kaynak ve lisans: `rag/docs/KAYNAK.md`), indeks kurucu ve arama |
| `arayuz.py`, `web/` | Web arayüzü: sunucu (`web/server.py`) ve sayfa (`web/static/`) |
| `tests/` | Test seti (`experiments.json`), puanlayıcı, çevrimdışı testler (web sunucusu dahil) |

---

> **Not:** Projede yapay zekadan yardım alınmıştır.
