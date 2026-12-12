"""
arayuz.py - Web arayüzü: talimatı tarayıcıdan ver, dil modelini (Groq / Ollama) seç,
ajanların çalışmasını ve plakadaki sonucu izle, kritik işlemi tarayıcıdan onayla.

Çalıştırma (venv açıkken, proje klasöründe):
    python arayuz.py                      (tarayıcıda http://127.0.0.1:8000 açılır)
    python arayuz.py --port 8080          (başka port)
    python arayuz.py --tarayici-acma      (tarayıcıyı kendin aç)

Sunucu ve sayfa web/ klasöründe. Yeni paket gerekmez.
"""

import sys

from web.server import main

if __name__ == "__main__":
    sys.exit(main())
