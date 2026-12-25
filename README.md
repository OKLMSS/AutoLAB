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

## Raporlar ve ölçüm verisi

| Dosya / klasör | Ne |
|---|---|
| **`Agentic-Lab_Final_Degerlendirme_Raporu.md`** (`.docx`) | **Güncel rapor.** İki modelle 240 koşuluk ölçüm, güven aralıkları, güvenlik katmanı, üç yoldan doğrulanmış puanlama, sınırlılıklar ve yapay zekâ kullanım beyanı. |
| `results/` | Güçlü modelin ölçümü (Groq, openai/gpt-oss-120b): **96 koşu**. `results.csv`, koşu başına ham kayıt (`eval_raw/`), `ozet.md`, grafikler, onay kaydı. |
| `sonuc_ollama/` | Yerel modelin ölçümü (Ollama, qwen3.5:9b): **144 koşu**. Aynı dosya düzeni. |
| `degerlendirme_60_kosu/` | Daha önceki 60 koşuluk ölçümün verisi. Geçmiştir, güncel sonuç değildir. |
| `Agentic-Lab_60_Kosuluk_Degerlendirme_Raporu.md` (`.docx`) | O eski ölçümün raporu. |

Rapordaki her sayı bu klasörlerdeki ham kayıtlardan üretilir; `python eval_report.py` ile
yeniden üretilebilir. Ana bulgu: doğrulama katmanının değeri, altındaki dil modelinin hata
oranına bağlıdır — güçlü modelde bütün koşullar %92-96'da toplanırken (katmana yakalayacak iş
kalmıyor), yerel modelde aynı katman hatalı planların %88'ini kod yazılmadan önce engelliyor.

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
İndeks (`rag/index/`) ve `.env` GitHub'a gönderilmez. Değerlendirme sonuçları (`results/`)
artık depoya girer: rapordaki sayılar depodan doğrulanabilsin diye. Yeni bir ölçüm setine
geçerken eski sonuçları `results/` içinden `degerlendirme_60_kosu/` gibi **depoya girecek** bir
klasöre taşıyın; `results/onceki_*/` yok sayılır, oradaki veri GitHub'a gitmez.

## Çalıştırma

| Komut | Ne yapar | LLM isteği |
|---|---|---|
| `python main.py "talimat"` | Birleşik sistem | başarıda 3 |
| `python arayuz.py` (Windows: `arayuzu_ac.bat`) | Aynı sistem, tarayıcıdan: talimat, Groq / Ollama seçimi, insan onayı, plakada sonuç | başarıda 3 |
| `python main.py --kosul klasik_rag "talimat"` | Aynı sistem, bir karşılaştırma koşulunda | 2-3 |
| `python run_eval.py` | 4 koşul × 12 görev × 5 tekrar = 240 koşu; kaldığı yerden devam eder | koşu başına 2-3+ |
| `python run_eval.py --kosul rag_dogrulayici` | Yalnızca seçilen koşul(lar) | |
| `python run_eval.py --gorev T2 T4 --tekrar 2` | Ölçümü daralt (kota yetmediğinde); daraltmayı raporda yaz | |
| `python run_eval.py --klasor sonuc_ollama` | Başka bir klasöre ölç; farklı model kullanacaksan şart | |
| `python -m safety.rules` | Kritik işlemler listesi (insan onayına giden işlemler) | yok |
| `python eval_report.py` | `results/` içinde özet tablo (başarı, F1, nRMSE, hatalı plan engelleme) ve grafikler | yok |
| `python -m unittest tests.test_offline` | Çevrimdışı testler (sahte LLM), 101 test | yok |

Dil modeli `.env`'deki `LLM_PROVIDER` ile seçilir: `groq` (varsayılan) ya da `ollama` (yerel
model); web arayüzünde tek tıkla da değişir. Model adı `GROQ_MODEL` / `OLLAMA_MODEL` ile
değiştirilebilir. Tek bir komut için PowerShell'de:

```
$env:LLM_PROVIDER="ollama"; python main.py "Kaba 50 µL sıvı koy"
```

Linux: `LLM_PROVIDER=ollama python main.py "Kaba 50 µL sıvı koy"`. Model bir kez indirilir:
`ollama pull qwen3.5:9b`.

Yerel model (varsayılan `qwen3.5:9b`, 12 GB ekran kartında çalışır) kota ve bekleme olmadan
hızlı deneme ve hata ayıklama içindir; önce `ollama serve` çalışmalıdır. Groq'un ücretsiz
katmanında dakikada ~8K token sınırı olduğu için `run_eval.py` istekler arasında 7 saniye bekler;
Ollama'da bu bekleme uygulanmaz (240 koşuda ~2,5 saat fark eder). Groq'un günlük token sınırı da
ölçümün boyutunu belirler: ölçülen hız yaklaşık 25 koşu/gündür. Groq'ta dakikalık sınıra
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

Bütün koşullarda aynı kalanlar: model, Ana ajanın plan istemi, 12 görev, 5 tekrar, güvenlik
kuralları ve insan onayı, Yürütücünün simülatörde öz-düzeltmesi. Ölçüler: başarı, F1 (prosedür
doğruluğu), nRMSE (sayısal hata), hatalı plan engelleme (halüsinasyon engelleme), **yanlış ret
oranı** (yanlış reddedilen doğru plan / görülen doğru plan), LLM çağrısı ve süre. Her koşuda
puanlayıcının sonucu, ondan bağımsız yazılmış ikinci bir hesapla (`tests/independent.py`)
karşılaştırılır; fark `puanlama_uyusmazligi` sütununa yazılır ve özette raporlanır. Hyper-RAG ya da MEGA-RAG ileride eklenirse yeni bir koşul olarak K4 ile karşılaştırılır.

## Test seti

`tests/experiments.json` 12 görev içerir; her görevin beklenen sonucu dosyada yazılıdır.
Görevler, güvenlik kurallarının her birini en az iki görevde tetikleyecek biçimde seçildi.

| Görev | Ne ölçer | İnsan onayı |
|---|---|---|
| T1 | tek kaynaktan sekiz kuyuya dağıtım | hayır |
| T2 | 1:2 seri dilüsyon (hatalı plana yol açan zor görev) | hayır |
| T3 | oranlı karışımlar (1:1, 1:3, 3:1) | hayır |
| T4 | hedefi verilmemiş toplam hacim aktarımı | hayır |
| T5 | tehlikeli reaktif: asit | evet |
| T6 | pahalı reaktif: enzim | evet |
| T7 | pahalı + tehlikeli reaktif birlikte | evet |
| T8 | talimatta geçen sıcaklık (80 °C) | evet |
| T9 | sıcaklık + pahalı reaktif | evet |
| T10 | uç sayısı ve toplam hacim sınırı (3 × 4900 µL) | evet |
| T11 | uç sayısı ve toplam hacim sınırı (2 × 7300 µL) | evet |
| T12 | son hacim hesabı: kuyudan sonradan çekilen sıvı (hatalı plana yol açan zor görev) | hayır |

T4'ün eski hali ("Tek seferde 500 µL aktar") p300'ün 300 µL sınırıyla çeliştiği için
belirsizdi; talimat "toplam 500 µL aktar" olarak netleştirildi.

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
| `tests/` | Test seti (`experiments.json`, 12 görev), puanlayıcı, puanlayıcıdan bağımsız ikinci hesap (`independent.py`), çevrimdışı testler (web sunucusu dahil) |

---

> **Not:** Projede yapay zekadan yardım alınmıştır.
