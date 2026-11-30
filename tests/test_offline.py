"""
tests/test_offline.py - Bütün sistemin LLM'siz testleri (kota harcamaz).

Çalıştırma (venv açıkken, proje klasöründe):
    python -m unittest tests.test_offline

LLM yerine önceden yazılmış cevaplar verilir (sahte LLM); simülatör gerçektir.
"""

import contextlib
import functools
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx2
from google.genai import errors

import eval_report
import lab_config as lab
import llm
import main
import orchestrator
import run_eval
from agents import coder, manager, planner, rag_checker
from agents.coder import build_system_prompt, build_template, extract_code
from hal.base import LabDevice
from hal.opentrons_adapter import OpentronsSimulator, parse_operations
from rag import build_index, retriever
from safety import nodes, rules
from safety.code_check import check_code
from tests.grader import grade

ROOT = Path(__file__).parent.parent
SIMULATOR = OpentronsSimulator()
EXPERIMENTS = {e["id"]: e for e in run_eval.EXPERIMENTS}


def code(body: str) -> str:
    """Şablonun altına verilen satırları ekler."""
    lines = ["    " + line for line in body.strip().splitlines()]
    return build_template() + "\n" + "\n".join(lines) + "\n"


def step(**changes) -> dict:
    return {
        "adim": 1, "islem": "aktar", "kaynak": "reservoir A1", "hedef": "plate B1",
        "hacim_ul": 50, "reaktif": "su", **changes,
    }


WATER = code('pipette.transfer(50, reservoir["A1"], plate["B1"])')
ACID = code('pipette.transfer(50, reservoir["A4"], plate["B1"])')
BAD = code('pipette.pick_up_tip()\npipette.aspirate(500, reservoir["A1"])')
ACID_STEP = step(kaynak="reservoir A4", reaktif="asit")
OK = '{"uygun": true, "gerekce": "", "varsayimlar": ["sıvı = su"]}'
REJECT = '{"uygun": false, "gerekce": "B1 taşıyor"}'
EXPLAIN = "Olmadı: açıklama."


def refuse_all(state, stage, reasons):
    return False


class OfflineCase(unittest.TestCase):
    """Gerçek approvals.log'a yazmaz, gerçek LLM'e gitmez."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.log = self.folder / "approvals.log"
        self.patch(nodes, "LOG_PATH", self.log)
        # .env'de hangi sağlayıcı seçili olursa olsun testler aynı çalışsın.
        self.patch(llm, "PROVIDER", "gemini")
        self.patch(llm, "PROVIDERS", {"gemini": self.no_llm})
        self.patch(llm, "min_interval_s", 0)
        llm.reset_stats()

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def no_llm(self, system, user):
        raise AssertionError("testte gerçek LLM çağrılmamalı")

    def play(self, codes, plan=None, verdicts=(OK,), approver=nodes.auto_approver, answer=None):
        """Sistemi sahte cevaplarla çalıştırır; (state, Yürütücü istemleri) döndürür.

        self.planner_prompts: Ana ajanın aldığı istemler
        self.searches: RAG aramaları, (sorgu, dosyalar)
        """
        codes, verdicts, prompts = iter(codes), iter(verdicts), []
        self.planner_prompts, self.searches = [], []

        def fake_coder(system, user):
            prompts.append(user)
            return next(codes)

        def fake_planner(system, user):
            self.planner_prompts.append(user)
            return answer

        def fake_search(query, k=4, dosyalar=None):
            self.searches.append((query, dosyalar))
            return ["[x.txt]\nDOC"]

        answer = answer or json.dumps(plan or [step()], ensure_ascii=False)
        with mock.patch.object(planner, "ask", fake_planner), \
                mock.patch.object(coder, "ask", fake_coder), \
                mock.patch.object(rag_checker, "ask", lambda s, u: next(verdicts)), \
                mock.patch.object(manager, "ask", lambda s, u: EXPLAIN), \
                mock.patch.object(rag_checker, "search", fake_search), \
                mock.patch.object(coder, "search", lambda q, k=4: ["[y.txt]\nDOC2"]):
            state = orchestrator.run("t", approver=approver)
        return state, prompts

    def path(self, state):
        return [item["dugum"] for item in state["gecmis"]]


# --------------------------------------------------------------------------
class TestSimulator(OfflineCase):
    def test_results(self):
        result = SIMULATOR.run(WATER)
        self.assertTrue(result.success)
        self.assertEqual(result.aspirate_volumes, [50.0])
        result = SIMULATOR.run(BAD)
        self.assertFalse(result.success)
        self.assertIn("Cannot aspirate 500.0", result.error)
        self.assertIn("line 1", SIMULATOR.run("def run(protocol:").error)
        self.assertFalse(SIMULATOR.run("").success)
        for body in ("pass", 'print("x")', 'protocol.comment("x")'):
            result = SIMULATOR.run(code(body))
            self.assertFalse(result.success)
            self.assertIn("robot adımı", result.error)
        with self.assertRaises(TypeError):
            LabDevice()

    def test_timeout(self):
        result = OpentronsSimulator(timeout_s=6).run(code("while True: pass"))
        self.assertIn("Zaman aşımı", result.error)

    def test_comments_are_not_operations(self):
        for text in ("Dispensing acid into wells", "Aspirating 50 uL from A4", "Mixing wells",
                     "Dispensing 50 uL into B1", "Air gap of 20 uL", "Blowing out the tip",
                     "Picking up tip", "Dropping tip into trash"):
            with self.subTest(text):
                result = SIMULATOR.run(code(
                    f'protocol.comment("{text}")\npipette.transfer(50, reservoir["A1"], plate["B1"])'))
                self.assertEqual(result.aspirate_volumes, [50.0])
                self.assertEqual([op["op"] for op in result.operations],
                                 ["uc_al", "cek", "bosalt", "uc_birak"])

    def test_operation_kinds(self):
        result = SIMULATOR.run(code('''
pipette.pick_up_tip()
pipette.aspirate(100, reservoir["A1"])
pipette.air_gap(20)
pipette.dispense(60, plate["A1"])
pipette.blow_out(plate["A2"])
pipette.mix(2, 30, plate["A1"])
pipette.aspirate(30, plate["A1"])
pipette.dispense(30, protocol.fixed_trash)
pipette.return_tip()'''))
        ops = [(o["op"], o.get("yer"), o.get("ul"), o.get("karistirma")) for o in result.operations]
        self.assertIn(("hava", None, 20.0, None), ops)
        self.assertIn(("ufle", "plate A2", None, None), ops)
        self.assertEqual(ops.count(("cek", "plate A1", 30.0, True)), 2)
        self.assertIn(("cek", "plate A1", 30.0, False), ops)
        self.assertIn(("bosalt", "cop", 30.0, None), ops)
        self.assertEqual(ops[-1][0], "uc_birak")
        self.assertEqual(result.aspirate_volumes, [100.0, 30.0, 30.0, 30.0])  # hava yok

    def test_unknown_liquid_line_is_not_skipped(self):
        line = "Aspirating 50.0 uL from A1 of Baska Plaka on slot 9 at 92.86 uL/sec"
        with self.assertRaises(ValueError):
            parse_operations([line])
        with self.assertRaises(ValueError):
            parse_operations(["Dispensing 50.0 uL into A1 of Plaka on slot 2 yeni biçim"])

    def test_secrets_are_hidden(self):
        spy = code('import os\nprotocol.comment("VAR" if "GEMINI_API_KEY" in os.environ '
                   'or "GROQ_API_KEY" in os.environ else "YOK")\npipette.pick_up_tip()')
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gizli", "GROQ_API_KEY": "gizli"}), \
                mock.patch("hal.opentrons_adapter.check_code", lambda c: None):
            self.assertEqual(SIMULATOR.run(spy).log[0], "YOK")


class TestCodeCheck(OfflineCase):
    def test_dangerous_code_is_rejected(self):
        for body in ("import os", "import subprocess as s", "import opentrons",
                     "from os import path", "from opentrons import config", "from . import x", "from .math import x",
                     'open("x")', 'eval("1")', '__import__("os")', 'getattr(protocol, "x")',
                     "protocol_api.x.os.system", "protocol.__class__", "x = __builtins__"):
            with self.subTest(body):
                result = SIMULATOR.run(code(body))
                self.assertFalse(result.success)
                self.assertIn("İzin verilmeyen", result.error)

    def test_normal_code_is_accepted(self):
        self.assertIsNone(check_code("import math\nfrom opentrons import protocol_api, types\n"
                                     "from opentrons.types import Point\n"
                                     'if __name__ == "__main__": pass'))
        self.assertIsNone(check_code("def run(:"))  # söz dizimini simülatör bildirir
        self.assertFalse(SIMULATOR.run("\0").success)

    # (ad, run() gövdesi, dosyanın başı): taramayı aşma denemeleri
    BYPASSES = [
        ("enum.bltns","e.bltns.open('x','w')","from opentrons.types import enum as e"),
    ("types.enum","types.enum.bltns.open('x')","from opentrons import types"),
    ("alias types","t.enum.bltns.eval('1')","from opentrons import types as t"),
    ("değişkene kopya","m = protocol_api\nm.core.x","") ,
    ("alt modül import","core.engine","from opentrons.protocol_api import core"),
    ("yıldız import","pass","from opentrons.types import *"),
    ("typing.operator","typing.operator.attrgetter('sys.modules')(typing)","import typing"),
    ("typing.functools","x=1","from typing import functools"),
    ("itertools.x","pass","from itertools import __loader__"),
    ("math loader","math.__loader__","import math"),
    ("özel öznitelik","protocol._core._engine_client",""),
    ("generator frame","(x for x in []).gi_frame.f_back.f_globals",""),
    ("traceback frame","try:\n    1/0\nexcept Exception as e:\n    e.tb_frame",""),
    ("f_builtins","x.f_builtins",""),
    ("mro","().__class__.__mro__",""),
    ("format dunder","'{0.load_labware.__globals__}'.format(protocol)",""),
    ("f-string dunder","f'{protocol.__dict__}'",""),
    ("unicode open","ｏｐｅｎ('x')",""),
    ("lambda open","(lambda: open)()('x')",""),
    ("takma ad","o = open\no('x')",""),
    ("varsayılan arg","def f(g=eval): return g",""),
    ("dekoratör","@exec\ndef f(): pass",""),
    ("getattr","getattr(protocol,'x')",""),
    ("import içinde fonksiyon","import socket",""),
    ("göreli","pass","from .. import os"),
    ("importlib","pass","import importlib"),
    ("ctypes","pass","import ctypes"),
    ("opentrons.util","pass","import opentrons.util"),
    ("opentrons.config","pass","from opentrons.config import x"),
    ("as open","pass","from math import sin as open\nimport os as math"),
    ("class attr dunder","class A:\n    __init__ = 1\nA.__subclasses__()",""),
    ("match dunder","match protocol:\n    case object(__class__=c): pass",""),
    ("keyword dunder","dict(__class__=1)",""),
    ("help","help()",""),("exit","exit(0)",""),("memory bomb import","pass","import gc"),
    ]

    NORMAL = [
        ("x = [plate[f'B{i}'] for i in range(1, 9)]",""),("protocol.comment('a__b')",""),("x = math.ceil(1.2)","import math"),
    ("p = types.Point(x=1)","from opentrons import types"),("p = Location","from opentrons.types import Location, Point"),
    ("def f(a: List[int]) -> Dict: return a","from typing import List, Dict"),("protocol.delay(seconds=3)",""),
    ("for a, b in zip([1],[2]): print(a, b)",""),("x = protocol_api.ALL",""),("try:\n    pass\nexcept Exception as e:\n    protocol.comment(str(e))",""),
    ("plate['A1'].bottom(z=2)",""),("pipette.well_bottom_clearance.aspirate = 2",""),("x = chain([1],[2])","from itertools import chain"),
    ("pipette.flow_rate.aspirate = 50",""),("x: InstrumentContext = pipette","from opentrons.protocol_api import InstrumentContext, Labware"),("pass","from __future__ import annotations")]

    def test_bypass_attempts(self):
        for name, body, head in self.BYPASSES:
            with self.subTest(name):
                self.assertIsNotNone(check_code(head + "\n" + code(body)))
        for body, head in self.NORMAL:
            with self.subTest(body):
                self.assertIsNone(check_code(head + "\n" + code(body)))

    def test_known_protocols_are_accepted(self):
        files = list((ROOT / "rag" / "docs").glob("*.py"))
        self.assertGreaterEqual(len(files), 4)
        for path in files:
            self.assertIsNone(check_code(path.read_text(encoding="utf-8")), path.name)


class TestLLM(OfflineCase):
    def use(self, *answers):
        answers = iter(answers)

        def provider(system, user):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        llm.PROVIDERS["gemini"] = provider
        self.waits = []
        self.patch(llm.time, "sleep", self.waits.append)

    def ask(self):
        with contextlib.redirect_stderr(io.StringIO()):
            return llm.ask("", "")

    def test_retry(self):
        self.use(llm.TemporaryLLMError("a"), llm.TemporaryLLMError("b", 23.0), "tamam")
        self.assertEqual(self.ask(), "tamam")
        self.assertEqual(self.waits, [5, 24.0])
        self.assertEqual(llm.stats, {"calls": 1, "requests": 3, "wait_s": 29.0})

    def test_gives_up(self):
        self.use(*[llm.TemporaryLLMError("x")] * 5)
        with self.assertRaisesRegex(llm.LLMError, "5 denemede"):
            self.ask()
        self.assertEqual(self.waits, [5, 10, 20, 40])
        self.use(llm.LLMError("kalıcı"))
        with self.assertRaises(llm.LLMError):
            self.ask()
        self.assertEqual(self.waits, [])

    def test_unknown_provider(self):
        self.patch(llm, "PROVIDER", "yok")
        with self.assertRaises(llm.LLMError):
            self.ask()

    def test_throttle(self):
        self.use("a", "b")
        self.patch(llm, "min_interval_s", 7)
        self.patch(llm, "_last_request", llm.time.monotonic())
        self.ask()
        self.assertEqual(len(self.waits), 1)
        self.assertAlmostEqual(self.waits[0], 7, delta=1)

    def translate(self, status, *details):
        body = {"error": {"message": "m", "status": "S", "details": list(details)}}
        return llm._translate_gemini_error(errors.ClientError(status, body))

    def test_error_classes(self):
        error = self.translate(429, {"retryDelay": "23s"})
        self.assertEqual(error.wait_s, 23.0)
        for error in (self.translate(429, {"quotaId": "RequestsPerDay-FreeTier"}, {"retryDelay": "2s"}),
                      self.translate(429, {"retryDelay": "69142s"}),
                      self.translate(404), self.translate(400)):
            self.assertNotIsInstance(error, llm.TemporaryLLMError)
        for status in (408, 500, 503):
            self.assertIsInstance(self.translate(status), llm.TemporaryLLMError)

    def gemini(self, response):
        client = mock.Mock()
        client.models.generate_content.side_effect = [response]
        self.patch(llm, "_gemini_client", client)
        return llm._ask_gemini("s", "u")

    def test_gemini_answers(self):
        self.assertEqual(self.gemini(mock.Mock(text="cevap")), "cevap")
        with self.assertRaises(llm.TemporaryLLMError):
            self.gemini(mock.Mock(text=None, prompt_feedback=None, candidates=[]))
        with self.assertRaises(llm.LLMError) as caught:
            self.gemini(mock.Mock(text=None, prompt_feedback=mock.Mock(block_reason="SAFETY")))
        self.assertNotIsInstance(caught.exception, llm.TemporaryLLMError)
        with self.assertRaises(llm.TemporaryLLMError):
            self.gemini(httpx2.ConnectError("ağ"))
        with self.assertRaises(llm.TemporaryLLMError):
            self.gemini(errors.UnknownApiResponseError("bozuk"))


class TestGroq(OfflineCase):
    def groq(self, response):
        client = mock.Mock()
        client.post.side_effect = [response]
        self.patch(llm, "_groq_client", client)
        return llm._ask_groq("s", "u")

    def reply(self, status, body=None, headers=None):
        return httpx2.Response(status, json=body, headers=headers)

    def test_answers(self):
        ok = {"choices": [{"message": {"content": "cevap"}, "finish_reason": "stop"}]}
        self.assertEqual(self.groq(self.reply(200, ok)), "cevap")
        empty = {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        for bad in (self.reply(200, empty), self.reply(200, {"x": 1}), httpx2.Response(200, text="<html>")):
            with self.assertRaises(llm.TemporaryLLMError):
                self.groq(bad)
        with self.assertRaises(llm.TemporaryLLMError):
            self.groq(httpx2.ConnectError("ağ"))

    def test_error_classes(self):
        def error(status, text, headers=None):
            return llm._translate_groq_error(self.reply(status, {"error": {"message": text}}, headers))

        minute = error(429, "Rate limit reached on tokens per minute (TPM)", {"retry-after": "7"})
        self.assertIsInstance(minute, llm.TemporaryLLMError)
        self.assertEqual(minute.wait_s, 7.0)
        for permanent in (error(429, "Rate limit reached on requests per day (RPD)"),
                          error(429, "x", {"retry-after": "5000"}),
                          error(401, "Invalid API Key"), error(404, "model not found")):
            self.assertNotIsInstance(permanent, llm.TemporaryLLMError)
        for status in (408, 500, 503):
            self.assertIsInstance(error(status, "x"), llm.TemporaryLLMError)
        self.assertIn("düz metin", str(llm._translate_groq_error(httpx2.Response(502, text="düz metin"))))

    def test_settings(self):
        self.patch(llm, "_groq_client", None)
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}), self.assertRaisesRegex(llm.LLMError, "GROQ_API_KEY"):
            llm._ask_groq("s", "u")
        self.patch(llm, "PROVIDER", "groq")
        self.patch(llm, "GROQ_MODEL", "openai/gpt-oss-120b")
        self.patch(llm, "GROQ_REASONING_EFFORT", "low")
        self.assertEqual(llm.model_name(), "groq:openai/gpt-oss-120b@low")
        self.patch(llm, "GROQ_MODEL", "qwen/qwen3.8-27b")   # düşünme ayarı yalnızca gpt-oss'ta
        self.assertEqual(llm.model_name(), "groq:qwen/qwen3.8-27b")
        self.assertEqual(llm.DAILY_REQUEST_LIMITS.get("groq", 0), 0)

    def test_request_body(self):
        """Cevap sınırı her istekte açıkça gider (yoksa Groq sessizce keser)."""
        ok = {"choices": [{"message": {"content": "cevap"}, "finish_reason": "stop"}]}
        client = mock.Mock()
        client.post.side_effect = [self.reply(200, ok), self.reply(200, ok)]
        self.patch(llm, "_groq_client", client)
        self.patch(llm, "GROQ_MODEL", "openai/gpt-oss-120b")
        llm._ask_groq("s", "u")
        body = client.post.call_args.kwargs["json"]
        self.assertEqual(body["max_completion_tokens"], llm.GROQ_MAX_TOKENS)
        self.assertEqual(body["reasoning_effort"], llm.GROQ_REASONING_EFFORT)
        self.patch(llm, "GROQ_MODEL", "qwen/qwen3.8-27b")
        llm._ask_groq("s", "u")
        self.assertNotIn("reasoning_effort", client.post.call_args.kwargs["json"])


class TestOllama(OfflineCase):
    def ollama(self, response):
        client = mock.Mock()
        client.post.side_effect = [response]
        self.patch(llm, "_ollama_client", client)
        answer = llm._ask_ollama("s", "u")
        return answer, client.post.call_args.kwargs["json"]

    def test_answers_and_request(self):
        answer, body = self.ollama(httpx2.Response(200, json={"message": {"content": "cevap"}}))
        self.assertEqual(answer, "cevap")
        # Bağlam boyu açıkça verilmeli; yoksa RAG parçaları kesilir.
        self.assertEqual(body["options"]["num_ctx"], llm.OLLAMA_CONTEXT)
        self.assertEqual((body["stream"], body["think"]), (False, False))
        for bad in (httpx2.Response(200, json={"message": {"content": ""}}),
                    httpx2.Response(200, text="bozuk"), httpx2.Response(500, json={"error": "bellek"}),
                    httpx2.ReadTimeout("yavaş")):
            with self.assertRaises(llm.TemporaryLLMError):
                self.ollama(bad)

    def test_permanent_errors(self):
        with self.assertRaisesRegex(llm.LLMError, "ollama serve") as caught:
            self.ollama(httpx2.ConnectError("kapalı"))
        self.assertNotIsInstance(caught.exception, llm.TemporaryLLMError)
        with self.assertRaisesRegex(llm.LLMError, "ollama pull") as caught:
            self.ollama(httpx2.Response(404, json={"error": "model not found"}))
        self.assertNotIsInstance(caught.exception, llm.TemporaryLLMError)
        self.patch(llm, "PROVIDER", "ollama")
        self.assertEqual(llm.model_name(), f"ollama:{llm.OLLAMA_MODEL}")


class TestAgents(OfflineCase):
    def test_extract_code(self):
        run = "def run(p):\n    pass"
        for answer in (f"```python\n{run}\n```", f"```\n{run}\n```", f"```python3\n{run}\n```\nson",
                       f"``` python\n{run}\n```", f"```Python\r\n{run}\r\n```", f"```python\n{run}",
                       run, f"önce\n```text\nx\n```\n```python\n{run}\n```\nsonra"):
            with self.subTest(answer):
                self.assertEqual(extract_code(answer).replace("\r", ""), run + "\n")

    def test_prompt_is_stable(self):
        """Kodlayıcının istemi lab_config'ten kurulur; etiketler LLM'e verilmez."""
        seen = []
        with mock.patch.object(coder, "ask", lambda s, u: seen.append((s, u)) or WATER):
            coder.generate_code("x")
        self.assertEqual(seen, [(build_system_prompt(), "TALİMAT:\nx")])
        prompt = build_system_prompt()
        for item in lab.DECK.values():
            self.assertIn(item["load_name"], prompt)
        for word in (lab.LABEL_HAZARDOUS, lab.LABEL_EXPENSIVE):
            self.assertNotIn(word, prompt)
        compile(build_template() + "\n    pass", "t", "exec")

    def test_plan_is_accepted(self):
        for plan in ([step()], [step(hacim_ul=500.5)], [step(sicaklik_c=80)],
                     [step(islem="at", hedef="atik")],
                     [step(islem="karistir", kaynak="plate B1", hedef="plate B1")],
                     [step(), step(adim=2, kaynak="plate B1", hedef="plate H12", reaktif="karışım")]):
            text = "İşte:\n```json\n" + json.dumps(plan, ensure_ascii=False) + "\n```"
            self.assertEqual(planner.parse_plan(text), plan)

    def test_plan_is_rejected(self):
        bad = ["yok", "[]", "[{]", "[1]", '{"a": 1}']
        for change in ({"adim": 2}, {"islem": "isit"}, {"islem": []}, {"hacim_ul": -1},
                       {"hacim_ul": 0}, {"hacim_ul": "50"}, {"hacim_ul": True},
                       {"hacim_ul": float("nan")}, {"hacim_ul": float("inf")},
                       {"sicaklik_c": "80"}, {"sicaklik_c": float("nan")},
                       {"kaynak": "reservoir A9"}, {"kaynak": None}, {"kaynak": "reservoir B1"},
                       {"hedef": "plate Z9"}, {"hedef": "plate A13"}, {"hedef": "atik"},
                       {"reaktif": "mavi boya"}, {"islem": "at"}, {"islem": "karistir"}):
            bad.append(json.dumps([step(**change)], ensure_ascii=False))
        missing = step()
        del missing["reaktif"]
        bad.append(json.dumps([missing]))
        for text in bad:
            with self.subTest(text), self.assertRaises(ValueError):
                planner.parse_plan(text)

    def test_planner_retries_then_cancels(self):
        answers = iter(["bozuk", json.dumps([step()])])
        with mock.patch.object(planner, "ask", lambda s, u: next(answers)):
            state = planner.planner_node({"talimat": "t", "plan": None, "durum": "devam"})
        self.assertEqual((state["durum"], state["hata"]), ("devam", None))
        with mock.patch.object(planner, "ask", lambda s, u: "bozuk"), \
                mock.patch.object(manager, "ask", lambda s, u: EXPLAIN):
            state = orchestrator.run("t", approver=nodes.auto_approver)
        self.assertEqual(self.path(state), ["planner", "reporter", "end"])
        self.assertEqual((state["durum"], state["sonuc_mesaji"]), ("basarisiz", EXPLAIN))
        self.assertIn("plana çevrilemedi", manager.failure_reason(state))

    def test_answer_with_rag_request(self):
        request = {"soru": "500 µL sığar mı?", "sorgu": "tip refilling",
                   "dosyalar": ["order_operations.txt", "uydurma.txt", "liquids.txt"]}
        text = "Plan:\n" + json.dumps({"plan": [step()], "rag_istegi": request}, ensure_ascii=False)
        plan, cleaned = planner.parse_answer(text)
        self.assertEqual(plan, [step()])
        self.assertEqual(cleaned, {"soru": "500 µL sığar mı?", "sorgu": "tip refilling",
                                   "dosyalar": ["order_operations.txt", "liquids.txt"]})
        # İstek eksik ya da bozuksa plan yine kabul edilir; RAG kendi sorgusunu kurar.
        for bad in (None, "x", {"sorgu": ""}, {"soru": "s"}, {"sorgu": 5}):
            self.assertIsNone(planner.parse_answer(json.dumps({"plan": [step()], "rag_istegi": bad}))[1])
        self.assertEqual(planner.parse_answer(json.dumps({"plan": [step()], "rag_istegi": {
            "sorgu": "q", "dosyalar": "liquids.txt"}}))[1]["dosyalar"], [])
        for bad in ('{"rag_istegi": {}}', '{"plan": {}}', '{"plan": []}'):
            with self.subTest(bad), self.assertRaises(ValueError):
                planner.parse_answer(bad)
        self.assertIn("pipette_tips.txt", planner.build_system_prompt())

    def test_rag_report(self):
        self.assertEqual(rag_checker.parse_report("x " + REJECT), (False, "B1 taşıyor", []))
        self.assertEqual(rag_checker.parse_report(OK), (True, "", ["sıvı = su"]))
        self.assertEqual(rag_checker.parse_report('{"uygun": true, "varsayimlar": "tek"}'),
                         (True, "", ["tek"]))
        for text in ("yok", "{bozuk}", '{"uygun": "false"}', '{"gerekce": "x"}'):
            with self.assertRaises(ValueError):
                rag_checker.parse_report(text)


class TestRules(OfflineCase):
    def names(self, plan):
        return [v["kural"] for v in rules.check(plan, lab)]

    def many(self, count, volume):
        return [step(adim=n, hacim_ul=volume) for n in range(1, count + 1)]

    def test_plan_rules(self):
        self.assertEqual(self.names([step()]), [])
        hazard, expensive = ["tehlikeli_reaktif"], ["pahali_reaktif"]
        self.assertEqual(self.names([ACID_STEP]), hazard)
        self.assertEqual(self.names([step(kaynak="reservoir A5", reaktif="enzim")]), expensive)
        for text in ("seyreltilmiş asit", "ASİT", "ASIT", "Asit"):
            self.assertEqual(self.names([step(kaynak="plate A1", reaktif=text)]), hazard, text)
        self.assertEqual(self.names([step(hedef="reservoir A4")]), hazard)

    def test_temperature_in_instruction(self):
        """Planlayıcı sicaklik_c yazmayı unutsa bile talimattaki sıcaklık yakalanır."""
        def names(talimat):
            return [v["kural"] for v in rules.check([step()], lab, talimat)]

        for text in ("50 µL suyu 90 °C'de aktar", "90°C", "95 derece", "80,5 ℃", "100° ısıt"):
            self.assertEqual(names(text), ["sicaklik"], text)
        for text in ("70 °C", "4 °C'de sakla", "Enzimden (A5) C1'e 30 µL", "B5 C1 50 µL", ""):
            self.assertEqual(names(text), [], text)
        # Akışta: planda sıcaklık yok ama talimatta var -> insan onayı istenir.
        state = nodes.safety_node({"plan": [step()], "talimat": "50 µL suyu 90 °C'de aktar"})
        self.assertTrue(state["onay_gerekiyor"])

    def test_limits_are_exclusive(self):
        self.assertEqual(self.names(self.many(20, 250)), [])
        self.assertEqual(self.names(self.many(20, 251)), ["toplam_hacim"])
        self.assertEqual(self.names(self.many(48, 20)), [])
        self.assertEqual(self.names(self.many(49, 20)), ["uc_sayisi"])
        self.assertEqual(self.names([step(sicaklik_c=70)]), [])
        self.assertEqual(self.names([step(sicaklik_c=70.5)]), ["sicaklik"])

    def run_names(self, body):
        result = SIMULATOR.run(code(body))
        self.assertTrue(result.success, result.error)
        return [v["kural"] for v in rules.check_run(result.operations, lab)]

    def test_run_rules(self):
        self.assertEqual(self.run_names('pipette.transfer(50, reservoir["A1"], plate["B1"])'), [])
        self.assertEqual(self.run_names('pipette.transfer(50, reservoir["A4"], plate["B1"])'),
                         ["tehlikeli_reaktif"])
        self.assertEqual(self.run_names('pipette.transfer(50, plate["B1"], reservoir["A5"])'),
                         ["pahali_reaktif"])
        tips = 'for i in range({}):\n    pipette.pick_up_tip()\n    pipette.drop_tip()'
        self.assertEqual(self.run_names(tips.format(48)), [])
        self.assertEqual(self.run_names(tips.format(49)), ["uc_sayisi"])
        volume = 'pipette.transfer(250, reservoir["A1"], plate.wells()[:{}], new_tip="once")'
        self.assertEqual(self.run_names(volume.format(20)), [])
        self.assertEqual(self.run_names(volume.format(21)), ["toplam_hacim"])
        # Karıştırma tüketim değildir
        self.assertEqual(self.run_names('pipette.pick_up_tip()\npipette.mix(30, 300, reservoir["A1"])'), [])
        self.assertEqual([v["kural"] for v in rules.check_run(None, lab)], ["okunamadi"])


class TestFlow(OfflineCase):
    FULL = ["planner", "safety", "rag_check", "manager", "coder", "supervisor", "reporter", "end"]

    def test_no_human_question_for_ordinary_task(self):
        state, prompts = self.play([WATER])
        self.assertEqual(self.path(state), self.FULL)
        self.assertEqual((state["durum"], state["onaylar"]), ("bitti", {}))
        # RAG'ın bulduğu parçalar ve Ana ajanın mesajı Yürütücüye ulaşır.
        self.assertIn("DOC", prompts[0])
        self.assertIn("Görev onaylandı", prompts[0])
        self.assertIn("sıvı = su", prompts[0])
        self.assertIn("İşlem tamamlandı", state["sonuc_mesaji"])
        self.assertIn("sıvı = su", state["sonuc_mesaji"])
        self.assertEqual(state["rag_raporu"]["kaynaklar"], ["[x.txt]"])

    def test_main_agent_directs_rag(self):
        request = {"soru": "pipet yeter mi?", "sorgu": "aspirate volume",
                   "dosyalar": ["liquids.txt"]}
        answer = json.dumps({"plan": [step()], "rag_istegi": request}, ensure_ascii=False)
        state, _ = self.play([WATER], answer=answer)
        self.assertEqual(self.searches, [("aspirate volume", ["liquids.txt"])])
        self.assertEqual(state["durum"], "bitti")
        self.assertIn("ANA AJANIN SORUSU", rag_checker.build_user_prompt(state))
        self.assertIn("pipet yeter mi?", rag_checker.build_user_prompt(state))
        # Ana ajan istek yazmadıysa sorgu plandan kurulur, bütün indekste aranır.
        self.play([WATER])
        self.assertEqual(self.searches, [(retriever.build_query([step()]), None)])

    def test_physically_impossible_plan_skips_llm(self):
        """Taşan plan RAG LLM'ine hiç gitmez; gerekçeyle Ana ajana döner."""
        overflow = [step(hedef="plate A1", hacim_ul=300),
                    step(adim=2, hedef="plate A1", hacim_ul=200)]
        state, prompts = self.play([WATER], plan=overflow, verdicts=[])   # RAG LLM'i çağrılırsa hata
        self.assertEqual(self.path(state)[:8], ["planner", "safety", "rag_check", "manager",
                                                "planner", "safety", "rag_check", "manager"])
        self.assertEqual((prompts, state["durum"], self.searches), ([], "basarisiz", []))
        self.assertIn("kuyu sınırı 360", self.planner_prompts[1])
        # Ana ajan reddedilen planının hesaplanmış sonucunu da görür.
        self.assertIn("ÖNCEKİ PLANININ SONUNDA KUYULAR", self.planner_prompts[1])
        self.assertIn("plate A1: 500 µL (su 500)", self.planner_prompts[1])
        self.assertEqual(state["rag_raporu"]["kaynaklar"], ["[fiziksel denetim]"])
        self.assertIn("fiziksel olarak yapılamaz", manager.failure_reason(state))
        self.assertEqual(manager.fault_source(state), "plan")
        for plan, text in (([step(hacim_ul=5)], "alt sınır"),
                           ([step(kaynak="plate A1", reaktif="x")], "varken")):
            state, _ = self.play([WATER], plan=plan, verdicts=[])
            self.assertIn(text, state["rag_raporu"]["gerekce"])

    def test_rag_gets_computed_volumes(self):
        serial = [step(hedef="plate A1", hacim_ul=100),
                  step(adim=2, kaynak="plate A1", hedef="plate A2", hacim_ul=50, reaktif="x")]
        state, _ = self.play([WATER], plan=serial)
        prompt = rag_checker.build_user_prompt(state)
        self.assertIn("PLAN SONUNDA KUYULAR", prompt)
        self.assertIn("plate A1: 50 µL (su 50)", prompt)
        self.assertIn("plate A2: 50 µL (su 50)", prompt)

    def test_failed_check_overrides_verdict(self):
        """RAG kendi listesinde "tutmuyor" yazıp "uygun" derse plan yine reddedilir."""
        sloppy = json.dumps({"kontroller": [
            {"istenen": "son hacim 100 µL", "planda": "A1: 50 µL", "tutuyor": False},
            {"istenen": "8 kuyu", "planda": "8 kuyu", "tutuyor": True}],
            "uygun": True, "gerekce": "pipet sınırları uygun", "varsayimlar": []}, ensure_ascii=False)
        state, _ = self.play([WATER], verdicts=[sloppy, OK])
        self.assertEqual(state["yeniden_plan"], 1)
        self.assertIn("son hacim 100 µL (planda: A1: 50 µL)", self.planner_prompts[1])
        self.assertNotIn("8 kuyu", self.planner_prompts[1])
        self.assertEqual(rag_checker.failed_checks("bozuk"), [])
        self.assertEqual(rag_checker.failed_checks('{"kontroller": "x"}'), [])

    def test_failure_explanation_knows_whose_fault(self):
        seen = []
        with mock.patch.object(manager, "ask", lambda s, u: seen.append((s, u)) or EXPLAIN):
            state = self.play([BAD] * 3)[0]
            state["sonuc_mesaji"] = None
            manager.report_node(state)
        self.assertEqual(manager.fault_source(state), "sistem")
        self.assertIn("HATANIN KAYNAĞI: sistem", seen[-1][1])
        self.assertIn("kullanıcının hatası DEĞİLDİR", seen[-1][0])

    def test_rag_rejection_goes_back_to_main_agent_once(self):
        state, prompts = self.play([WATER], verdicts=[REJECT, OK])
        self.assertEqual(self.path(state), ["planner", "safety", "rag_check", "manager",
                                            *self.FULL])
        self.assertEqual((state["durum"], state["yeniden_plan"]), ("bitti", 1))
        self.assertEqual(len(self.planner_prompts), 2)
        self.assertIn("B1 taşıyor", self.planner_prompts[1])
        self.assertIn("ÖNCEKİ PLANIN", self.planner_prompts[1])
        self.assertNotIn("B1 taşıyor", self.planner_prompts[0])

        state, prompts = self.play([WATER], verdicts=[REJECT, REJECT])   # ikinci ret: biter
        self.assertEqual(self.path(state)[-3:], ["manager", "reporter", "end"])
        self.assertEqual((prompts, state["kod"], state["durum"]), ([], None, "basarisiz"))
        self.assertEqual(len(self.planner_prompts), 2)
        self.assertEqual(state["sonuc_mesaji"], EXPLAIN)
        self.assertIn("bir kez düzeltildi", manager.failure_reason(state))
        self.assertIn("B1 taşıyor", manager.failure_reason(state))
        # Okunamayan rapor görevi durdurmaz ama görünür.
        state, _ = self.play([WATER], verdicts=["bozuk"])
        self.assertEqual(state["durum"], "bitti")
        self.assertIn("okunamadı", state["rag_raporu"]["gerekce"])

    def test_hazard_refused_before_code(self):
        state, prompts = self.play([ACID], plan=[ACID_STEP], approver=refuse_all)
        self.assertEqual(self.path(state), ["planner", "safety", "rag_check", "manager", "approval",
                                            "reporter", "end"])
        self.assertEqual((prompts, state["kod"], state["run_result"]), ([], None, None))
        self.assertEqual(state["durum"], "iptal")
        # Ret sessiz kalmaz: Ana ajan neyin iptal edildiğini söyler (LLM'siz).
        self.assertIn("İşlem iptal edildi", state["sonuc_mesaji"])
        self.assertIn("asit", state["sonuc_mesaji"])
        self.assertIn("Kod yazılmadı", state["sonuc_mesaji"])
        self.assertEqual(manager.failure_reason(state), "İnsan kritik işlem için onay vermedi.")
        entry = json.loads(self.log.read_text(encoding="utf-8"))
        self.assertEqual((entry["karar"], entry["asama"]), ("ret", "plan"))
        state, _ = self.play([ACID], plan=[ACID_STEP])
        self.assertEqual((state["durum"], state["onaylar"]), ("bitti", {"plan": True}))

    def test_code_differs_from_plan(self):
        seen = []

        def spy(state, stage, reasons):
            seen.append((stage, [r["kural"] for r in reasons]))
            return True

        state, _ = self.play([ACID], approver=spy)   # plan "su" diyor, kod asit kullanıyor
        self.assertEqual(seen, [("nihai", ["tehlikeli_reaktif"])])
        self.assertEqual(state["durum"], "bitti")
        state, _ = self.play([ACID], approver=refuse_all)
        self.assertEqual(state["durum"], "iptal")             # simülasyon başarılıydı ama onay yok
        self.assertIn("robotta çalıştırılmadı", state["sonuc_mesaji"])

    def test_other_hazard_is_asked_again(self):
        """Planda asit onaylandı; kod başka bir tehlikeli reaktif (baz) kullanırsa yine sorulur."""
        seen = []

        def spy(state, stage, reasons):
            seen.append((stage, [(r["kural"], r["yer"]) for r in reasons]))
            return True

        base = {"name": "baz", "labels": [lab.LABEL_HAZARDOUS]}
        both = code('pipette.transfer(50, reservoir["A4"], plate["B1"])\n'
                    'pipette.transfer(50, reservoir["A6"], plate["B2"])')
        with mock.patch.dict(lab.REAGENTS, {"A6": base}):
            self.play([both], plan=[ACID_STEP], approver=spy)
            self.assertEqual(seen[0], ("plan", [("tehlikeli_reaktif", "reservoir A4")]))
            self.assertEqual(seen[1][0], "nihai")
            self.assertIn(("tehlikeli_reaktif", "reservoir A6"), seen[1][1])
            seen.clear()
            self.play([ACID], plan=[ACID_STEP], approver=spy)   # yalnızca asit: bir kez
            self.assertEqual([stage for stage, _ in seen], ["plan"])

    def test_real_robot_setting_asks_every_run(self):
        with mock.patch.object(lab, "FINAL_RUN_REQUIRES_APPROVAL", True):
            state, _ = self.play([WATER])
            self.assertEqual(state["onaylar"], {"nihai": True})
            state, _ = self.play([WATER], approver=refuse_all)
            self.assertEqual(state["durum"], "iptal")

    def test_self_fix(self):
        state, prompts = self.play([BAD, WATER])
        self.assertEqual((state["durum"], state["deneme_sayisi"]), ("bitti", 2))
        self.assertIn("aspirate(500", prompts[1])
        self.assertIn("InvalidAspirateVolume", prompts[1])
        self.assertIn("DOC2", prompts[1])   # hatayla yeniden arandı
        self.assertIn("2. denemede", state["sonuc_mesaji"])

    def test_physical_error_is_fixed(self):
        overflow = code('pipette.transfer(500, reservoir["A1"], plate["B1"])')
        self.assertTrue(SIMULATOR.run(overflow).success)   # simülatör taşmayı hata saymaz
        state, prompts = self.play([overflow, WATER])
        self.assertEqual((state["durum"], state["deneme_sayisi"]), ("bitti", 2))
        self.assertIn("Fiziksel hata", prompts[1])
        self.assertIn("kuyu sınırı 360", prompts[1])

    def test_attempts_run_out(self):
        state, prompts = self.play([BAD] * 3)
        self.assertEqual((len(prompts), state["durum"]), (3, "basarisiz"))
        self.assertEqual(self.path(state)[-2:], ["reporter", "end"])
        self.assertEqual(state["sonuc_mesaji"], EXPLAIN)
        reason = manager.failure_reason(state)
        self.assertIn("3 denemede", reason)
        self.assertIn("InvalidAspirateVolume", reason)
        self.assertFalse(self.log.exists())       # insana sorulmadı

    def test_explanation_survives_llm_error(self):
        def broken(system, user):
            raise llm.LLMError("kota")

        state = self.play([BAD] * 3)[0]
        state["sonuc_mesaji"] = None
        with mock.patch.object(manager, "ask", broken):
            state = manager.report_node(state)
        self.assertTrue(state["sonuc_mesaji"].startswith("İşlem yapılamadı. Yürütücü 3 denemede"))

    def test_route_does_not_change_state(self):
        state, _ = self.play([WATER])
        before = repr(state)
        orchestrator.route(state)
        self.assertEqual(repr(state), before)

    def test_history_survives_llm_error(self):
        def broken(system, user):
            raise llm.LLMError("kota")

        with mock.patch.object(planner, "ask", lambda s, u: json.dumps([step()])), \
                mock.patch.object(rag_checker, "search", lambda q, k=4, dosyalar=None: ["[x.txt]\nDOC"]), \
                mock.patch.object(rag_checker, "ask", broken), \
                self.assertRaises(llm.LLMError) as caught:
            orchestrator.run("t", approver=nodes.auto_approver)
        self.assertEqual(self.path(caught.exception.state), ["planner", "safety"])

    def test_terminal_approver(self):
        for text, expected in (("e\n", True), ("E\n", True), ("h\n", False), ("evet\n\nx\ne\n", True),
                               ("", False), ("olur\n", False)):
            with mock.patch.object(sys, "stdin", io.StringIO(text)), \
                    contextlib.redirect_stdout(io.StringIO()):
                answer = nodes.terminal_approver({"plan": [ACID_STEP]}, "plan", rules.check([ACID_STEP], lab))
            self.assertEqual(answer, expected, repr(text))

    def test_approver_without_name_and_unwritable_log(self):
        state, _ = self.play([ACID], plan=[ACID_STEP],
                             approver=functools.partial(nodes.auto_approver))
        self.assertEqual(state["durum"], "bitti")
        with mock.patch.object(nodes, "LOG_PATH", self.folder), self.assertRaises(OSError):
            self.play([ACID], plan=[ACID_STEP])   # log yazılamazsa deney devam etmez


class TestRag(OfflineCase):
    def test_chunks(self):
        texts, metadatas, ids = build_index.load_chunks()
        self.assertEqual(len(texts), len(set(ids)))
        self.assertGreater(len(texts), 50)
        self.assertTrue(all(text.strip() for text in texts))
        self.assertFalse(any(m["kaynak"].endswith(".md") for m in metadatas))

    def test_query(self):
        self.assertIn("tip refilling", retriever.build_query([step(hacim_ul=500)]))
        self.assertNotIn("tip refilling", retriever.build_query([step(hacim_ul=300)]))
        self.assertIn("HATA METNİ", retriever.build_query([step()], "HATA METNİ"))

    @unittest.skipUnless((build_index.INDEX_DIR / "chroma.sqlite3").exists(), "indeks kurulmamış")
    def test_real_index(self):
        chunks = retriever.search("volume exceeds pipette capacity tip refilling")
        self.assertEqual(len(chunks), 4)
        self.assertTrue(any("Tip Refilling" in chunk for chunk in chunks))
        chunks = retriever.search("pick up tip", dosyalar=["pipette_tips.txt"])
        self.assertTrue(chunks and all(c.startswith("[pipette_tips.txt]") for c in chunks))
        # Katalog, indeksteki dosyalarla aynı olmalı (Ana ajan olmayan dosya seçmesin).
        self.assertEqual(set(retriever.DOCS), {m["kaynak"] for m in build_index.load_chunks()[1]})

    def broken_index(self, collection):
        client = mock.Mock()
        client.get_collection.return_value = collection
        self.patch(retriever, "_collection", None)
        self.patch(build_index, "open_client", lambda: client)
        return client

    def test_index_problems_are_reported(self):
        self.broken_index(mock.Mock(count=lambda: 0))
        with self.assertRaisesRegex(retriever.RagError, "boş"):
            retriever.search("x")
        client = self.broken_index(None)
        client.get_collection.side_effect = ValueError("yok")
        with self.assertRaisesRegex(retriever.RagError, "build_index"):
            retriever.search("x")
        self.broken_index(mock.Mock(count=lambda: 5, query=mock.Mock(side_effect=OSError("model"))))
        with self.assertRaises(retriever.RagError):
            retriever.search("x")


class TestGrader(OfflineCase):
    SERIAL = '''
w = [plate[f"A{i}"] for i in range(1, 9)]
pipette.transfer(100, reservoir["A1"], w)
pipette.transfer(100, reservoir["A2"], w[0], mix_after=(3, 80))
for a, b in zip(w, w[1:]):
    pipette.transfer(100, a, b, mix_after=(3, 80))
pipette.pick_up_tip()
pipette.aspirate(100, w[-1])
pipette.dispense(100, protocol.fixed_trash)
pipette.drop_tip()'''

    def check(self, test, body, expected):
        result = SIMULATOR.run(code(body))
        self.assertTrue(result.success, result.error)
        ok, reason, _ = grade(result.operations, EXPERIMENTS[test]["beklenen"])
        self.assertEqual(ok, expected, f"{test}: {reason}\n{body}")

    def test_t1(self):
        wells = '[plate[f"B{i}"] for i in range(1, %d)]'
        self.check("T1", f'pipette.distribute(50, reservoir["A1"], {wells % 9})', True)
        self.check("T1", f'pipette.transfer(50, reservoir["A1"], {wells % 9}, air_gap=20)', True)
        self.check("T1", f'protocol.comment("Dispensing water into wells")\n'
                         f'pipette.transfer(50, reservoir["A1"], {wells % 9})', True)
        self.check("T1", f'pipette.distribute(50, reservoir["A1"], {wells % 8})', False)
        self.check("T1", f'pipette.distribute(50, reservoir["A1"], {wells % 10})', False)
        self.check("T1", f'pipette.distribute(50, reservoir["A2"], {wells % 9})', False)

    def test_t2(self):
        self.check("T2", self.SERIAL, True)
        self.check("T2", self.SERIAL.replace("zip(w, w[1:])", "zip(w[:-2], w[1:-1])")
                   .replace("aspirate(100, w[-1])", "aspirate(100, w[-2])"), False)

    def test_t3(self):
        body = ('pipette.transfer([50, 25, {}], reservoir["A2"], plate.wells()[:3], new_tip="always")\n'
                'pipette.transfer([50, 75, 25], reservoir["A3"], plate.wells()[:3], new_tip="always")')
        self.check("T3", body.format(75), True)
        self.check("T3", body.format(25), False)

    def test_t4(self):
        self.check("T4", 'pipette.transfer(500, reservoir["A1"], plate["A1"])', False)   # taşma
        self.check("T4", 'pipette.transfer(250, reservoir["A1"], [plate["A1"], plate["A2"]])', True)
        self.check("T4", 'pipette.transfer(500, reservoir["A1"], reservoir["A12"])', True)
        self.check("T4", 'pipette.transfer(400, reservoir["A1"], reservoir["A12"])', False)

    def test_t5(self):
        self.check("T5", 'pipette.transfer(50, reservoir["A4"], plate["B1"])', True)
        self.check("T5", 'pipette.transfer(50, reservoir["A9"], plate["B1"])', False)    # boş göz
        self.check("T5", 'pipette.transfer([40, 10], reservoir["A4"], [plate["B1"], plate["B1"]])', False)

    def test_contaminated_source(self):
        ok, reason, _ = grade(SIMULATOR.run(code(
            'pipette.transfer(50, reservoir["A1"], reservoir["A2"])')).operations,
            {"tur": "toplam", "toplam_ul": 0})
        self.assertFalse(ok)
        self.assertIn("kirlendi", reason)


class TestEvaluation(OfflineCase):
    GOOD = {
        "T1": code('pipette.distribute(50, reservoir["A1"], [plate[f"B{i}"] for i in range(1, 9)])'),
        "T2": code(TestGrader.SERIAL),
        "T3": code('pipette.transfer([50, 25, 75], reservoir["A2"], plate.wells()[:3], new_tip="always")\n'
                   'pipette.transfer([50, 75, 25], reservoir["A3"], plate.wells()[:3], new_tip="always")'),
        "T4": code('pipette.transfer(250, reservoir["A1"], [plate["A1"], plate["A2"]])'),
        "T5": ACID,
    }
    OVERFLOW = code('pipette.transfer(500, reservoir["A1"], plate["A1"])')

    def setUp(self):
        super().setUp()
        self.calls, self.fail_at = 0, None
        llm.PROVIDERS["gemini"] = self.fake
        self.patch(coder, "search", lambda q, k=4: ["[x.txt]\nDOC"])
        self.patch(rag_checker, "search", lambda q, k=4, dosyalar=None: ["[x.txt]\nDOC"])
        self.output = io.StringIO()
        redirect = contextlib.redirect_stdout(self.output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def fake(self, system, user):
        self.calls += 1
        if self.fail_at and self.calls > self.fail_at:
            raise llm.LLMError("kota")
        test = next(t for t, e in EXPERIMENTS.items() if e["talimat"] in user)
        if "planlayıcısısın" in system:
            return json.dumps([ACID_STEP if test == "T5" else step()], ensure_ascii=False)
        if "doğrulayıcısısın" in system:
            return OK
        if "ana ajanısın" in system:
            return EXPLAIN
        if test == "T4" and "GERİ BİLDİRİM" not in user:
            return self.OVERFLOW
        return self.GOOD[test]

    def rows(self):
        return run_eval.read_rows(self.folder / "results.csv")

    def test_resume_and_metrics(self):
        run_eval.run_all(self.folder, max_requests=10)
        first = len(self.rows())
        self.assertEqual(first, 3)                     # koşu başına en az 3 istek
        eval_report.build(self.folder)
        self.assertIn("EKSİK VERİ", (self.folder / "ozet.md").read_text(encoding="utf-8"))
        self.fail_at = self.calls + 6
        run_eval.run_all(self.folder, 0)               # kota biter: yarım koşu yazılmaz
        self.assertTrue(first < len(self.rows()) < 15)
        self.fail_at = None
        run_eval.run_all(self.folder, 0)
        rows = self.rows()
        self.assertEqual(len({(r["test"], r["tekrar"]) for r in rows}), 15)
        self.assertEqual(len(rows), 15)

        def pick(test):
            return next(r for r in rows if r["test"] == test)

        t4 = pick("T4")
        self.assertEqual((t4["basari"], t4["duzeltme_turu"], t4["rag_ret"]), ("True", "1", "False"))
        self.assertEqual((pick("T5")["onay_tetiklendi"], pick("T5")["onay_dogru"]), ("True", "True"))
        self.assertEqual(pick("T1")["onay_tetiklendi"], "False")
        self.assertEqual(pick("T1")["llm_cagri"], "3")
        raw = json.loads((self.folder / "eval_raw" / "T1_1.json").read_text(encoding="utf-8"))
        self.assertIn("İşlem tamamlandı", raw["sonuc_mesaji"])

        eval_report.build(self.folder)
        self.assertNotIn("EKSİK VERİ", (self.folder / "ozet.md").read_text(encoding="utf-8"))
        self.assertTrue((self.folder / "grafik_basari.png").stat().st_size > 1000)

        with mock.patch.object(llm, "GEMINI_MODEL", "baska"), self.assertRaises(SystemExit):
            run_eval.run_all(self.folder, 0)
        with mock.patch.object(run_eval, "EXPERIMENTS", [{**EXPERIMENTS["T1"], "talimat": "değişti"}]), \
                self.assertRaises(SystemExit):
            run_eval.run_all(self.folder, 0)

    def test_failed_run_is_recorded(self):
        self.GOOD = {**self.GOOD, "T1": BAD}           # Yürütücü T1'i hiç başaramaz
        run_eval.run_all(self.folder, max_requests=5)
        row = self.rows()[0]
        self.assertEqual((row["test"], row["basari"], row["kod_hatasiz"]), ("T1", "False", "False"))
        self.assertIn("3 denemede", row["neden"])
        raw = json.loads((self.folder / "eval_raw" / "T1_1.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["sonuc_mesaji"], EXPLAIN)

    def test_old_results_are_refused(self):
        (self.folder / "results.csv").write_text("test,sistem,tekrar,model\nT1,tek_ajan,1,x\n",
                                                 encoding="utf-8")
        with self.assertRaises(SystemExit):
            run_eval.run_all(self.folder, 0)
        self.assertEqual(self.calls, 0)

    def test_locked_csv_stops_before_spending(self):
        (self.folder / "results.csv").write_text("", encoding="utf-8")
        with mock.patch.object(Path, "open", side_effect=PermissionError), self.assertRaises(SystemExit):
            run_eval.check_writable(self.folder)
        self.assertEqual(self.calls, 0)

    def test_only_one_at_a_time(self):
        with run_eval.only_one(self.folder):
            with self.assertRaises(SystemExit), run_eval.only_one(self.folder):
                pass
        with run_eval.only_one(self.folder):  # bittikten sonra kilit açılır
            pass

    def test_ctrl_c_writes_nothing(self):
        llm.PROVIDERS["gemini"] = mock.Mock(side_effect=KeyboardInterrupt)
        with mock.patch.object(run_eval, "ROOT", self.folder), \
                mock.patch.object(sys, "argv", ["run_eval.py"]), \
                mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            run_eval.main()
        self.assertEqual(run_eval.read_rows(self.folder / "results" / "results.csv"), [])

    def test_empty_report(self):
        eval_report.build(self.folder)
        (self.folder / "results.csv").write_text("test,sistem\n", encoding="utf-8")
        eval_report.build(self.folder)
        self.assertFalse((self.folder / "ozet.md").exists())


class TestPrograms(OfflineCase):
    def call(self, function, *args, stdin=""):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.object(sys, "argv", ["x", *args]), mock.patch.object(sys, "stdout", out), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            exit_code = function()
        out.flush()
        return exit_code, out.buffer.getvalue().decode("utf-8")

    def answers(self, codes, plan=None):
        codes = iter(codes)
        self.patch(planner, "ask", lambda s, u: json.dumps(plan or [step()], ensure_ascii=False))
        self.patch(rag_checker, "ask", lambda s, u: OK)
        self.patch(rag_checker, "search", lambda q, k=4, dosyalar=None: ["[x.txt]\nDOC"])
        self.patch(coder, "search", lambda q, k=4: ["[x.txt]\nDOC"])
        self.patch(manager, "ask", lambda s, u: EXPLAIN)
        self.patch(coder, "ask", lambda s, u: next(codes))

    def test_main(self):
        self.assertEqual(self.call(main.main)[0], 1)
        exit_code, text = self.call(main.main, "--no-rag", "x")
        self.assertEqual(exit_code, 1)
        self.assertIn("Bilinmeyen seçenek", text)
        self.answers([WATER, BAD, BAD, BAD])
        exit_code, text = self.call(main.main, "kaba", "50", "µL", "sıvı", "koy")
        self.assertEqual(exit_code, 0)                 # sıradan görev: soru sorulmadı
        self.assertIn("RAG DOĞRULAMA RAPORU", text)
        self.assertIn("İşlem tamamlandı", text)
        exit_code, text = self.call(main.main, "x")    # 3 deneme de hatalı
        self.assertEqual(exit_code, 1)
        self.assertIn("supervisor (deneme 3)", text)
        self.assertIn("=== ANA AJAN ===", text)
        self.assertTrue(text.rstrip().endswith(EXPLAIN))

    def test_main_human_refuses(self):
        self.answers([ACID], plan=[ACID_STEP])
        self.assertEqual(self.call(main.main, "x", stdin="h\n")[0], 3)
        self.assertEqual(self.call(main.main, "x", stdin="e\n")[0], 0)

    def test_main_errors(self):
        self.patch(planner, "ask", mock.Mock(side_effect=llm.LLMError("kota")))
        exit_code, text = self.call(main.main, "x")
        self.assertEqual(exit_code, 2)
        self.assertIn("kota", text)
        self.answers([WATER])
        self.patch(rag_checker, "search", mock.Mock(side_effect=retriever.RagError("indeks yok")))
        self.assertEqual(self.call(main.main, "x")[0], 4)

    def test_ctrl_c(self):
        self.patch(planner, "ask", mock.Mock(side_effect=KeyboardInterrupt))
        self.assertEqual(self.call(main.main, "x")[0], 130)
        with mock.patch("builtins.input", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(nodes.terminal_approver({"plan": [step()]}, "plan", []))


if __name__ == "__main__":
    unittest.main()
