@echo off
rem testleri_calistir.bat - Cift tiklayinca calisir (Windows):
rem   1) cevrimdisi testler (LLM kullanmaz, kota harcamaz)
rem   2) eski formatli sonuclari results\onceki_N klasorune tasir
rem   3) degerlendirme: 4 kosul x 5 test x 3 tekrar = 60 kosu
rem Yarida kalirsa tekrar cift tikla: degerlendirme kaldigi yerden devam eder.
chcp 65001 >nul
cd /d "%~dp0"

if not exist "venv\Scripts\activate.bat" (
  echo venv bulunamadi. README'deki kurulum adimlarini yap.
  pause
  exit /b 1
)
call "venv\Scripts\activate.bat"
if not exist "results" mkdir "results"

echo.
echo [1/3] Cevrimdisi testler calisiyor (LLM kullanmaz, birkac dakika surer)...
python -m unittest tests.test_offline > "results\test_cikti.txt" 2>&1
set TEST_SONUC=%errorlevel%
findstr /b /c:"Ran " /c:"OK" /c:"FAILED" "results\test_cikti.txt"
if not "%TEST_SONUC%"=="0" (
  echo.
  echo Testler basarisiz. Ayrinti: results\test_cikti.txt
  echo Degerlendirme baslatilmadi, kota harcanmadi.
  pause
  exit /b 1
)

echo.
echo [2/3] Eski sonuclar kontrol ediliyor...
if exist "results\results.csv" (
  findstr /b /c:"kosul," "results\results.csv" >nul
  if errorlevel 1 call :tasi
)

echo.
echo [3/3] Degerlendirme basliyor: 60 kosu, yaklasik bir saat surebilir.
echo Pencereyi kapatma. Yarida kalirsa bu dosyayi tekrar cift tikla.
python run_eval.py
echo.
echo Bitti. Ozet: results\ozet.md   Grafikler: results\grafik_basari.png, results\grafik_istek.png
pause
exit /b 0

:tasi
set N=1
:bul
if exist "results\onceki_%N%" (
  set /a N+=1
  goto bul
)
mkdir "results\onceki_%N%"
move "results\results.csv" "results\onceki_%N%\" >nul
if exist "results\ozet.md" move "results\ozet.md" "results\onceki_%N%\" >nul
if exist "results\grafik_basari.png" move "results\grafik_basari.png" "results\onceki_%N%\" >nul
if exist "results\grafik_istek.png" move "results\grafik_istek.png" "results\onceki_%N%\" >nul
if exist "results\eval_raw" move "results\eval_raw" "results\onceki_%N%\eval_raw" >nul
echo Eski sonuclar results\onceki_%N% klasorune tasindi.
goto :eof
