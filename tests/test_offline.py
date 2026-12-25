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
import math
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx2

import eval_report
import lab_config as lab
import llm
import main
import orchestrator
import run_eval
from agents import coder, manager, planner, rag_checker
from agents.coder import build_system_prompt, build_template, extract_code
from agents.supervisor import supervisor_node
from conditions import CONDITIONS
from hal.base import LabDevice, RunResult
from hal.opentrons_adapter import OpentronsSimulator, parse_operations
from rag import build_index, retriever
from safety import nodes, physical, rules
from safety.code_check import check_code
from safety.physical import Bench, check_plan
from tests import independent
from tests.grader import grade, plan_is_correct, scores
from web import server as web_server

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
        # .env'de hangi sağlayıcı seçili olursa olsun testler aynı, sahte sağlayıcıyla çalışsın.
        self.patch(llm, "PROVIDER", "sahte")
        self.patch(llm, "PROVIDERS", {"sahte": self.no_llm})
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
        self.assertEqual([op["op"] for op in result.operations], ["uc_al", "cek", "bosalt", "uc_birak"])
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
        self.assertEqual([o["ul"] for o in result.operations if o["op"] == "cek"],
                         [100.0, 30.0, 30.0, 30.0])  # hava çekme sayılmaz

    def test_unknown_liquid_line_is_not_skipped(self):
        line = "Aspirating 50.0 uL from A1 of Baska Plaka on slot 9 at 92.86 uL/sec"
        with self.assertRaises(ValueError):
            parse_operations([line])
        with self.assertRaises(ValueError):
            parse_operations(["Dispensing 50.0 uL into A1 of Plaka on slot 2 yeni biçim"])

    def test_liquid_while_moving(self):
        """aspirate(..., end_location=...) satırı (değerlendirmede K2 T5'i puanlanamaz yapmıştı)."""
        well = "A4 of NEST 12 Well Reservoir 15 mL on slot 3"
        line = f"Aspirating 50.0 uL from {well} at 92.86 uL/sec while moving to {well}"
        self.assertEqual(parse_operations([line]),
                         [{"op": "cek", "yer": "reservoir A4", "ul": 50.0, "karistirma": False}])
        with self.assertRaises(ValueError):   # başka kuyuya giderken çekmek: nereden alındığı belirsiz
            parse_operations([line.replace("moving to A4", "moving to A5")])

    def test_secrets_are_hidden(self):
        spy = code('import os\nprotocol.comment("VAR" if "HERHANGI_API_KEY" in os.environ '
                   'or "GROQ_API_KEY" in os.environ else "YOK")\npipette.pick_up_tip()')
        with mock.patch.dict(os.environ, {"HERHANGI_API_KEY": "gizli", "GROQ_API_KEY": "gizli"}), \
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

        llm.PROVIDERS["sahte"] = provider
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
        # Düşünmesini <think> içinde yazan modeller: düşünme atılır, yalnızca düşünme varsa tekrar.
        think = {"choices": [{"message": {"content": "<think>{x}</think>\n[1]"}}]}
        self.assertEqual(self.groq(self.reply(200, think)), "[1]")
        only = {"choices": [{"message": {"content": "<think>uzun</think>"}, "finish_reason": "length"}]}
        with self.assertRaises(llm.TemporaryLLMError):
            self.groq(self.reply(200, only))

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

    def test_thinking_is_removed(self):
        answer, _ = self.ollama(httpx2.Response(200, json={"message": {"content": "<think>a</think>b"}}))
        self.assertEqual(answer, "b")


class TestConfigure(OfflineCase):
    """Web arayüzünün sağlayıcı/model değiştirmesi (llm.configure)."""

    def setUp(self):
        super().setUp()
        for name in ("GROQ_MODEL", "GROQ_REASONING_EFFORT", "OLLAMA_MODEL", "OLLAMA_URL",
                     "OLLAMA_CONTEXT", "_groq_client"):
            self.patch(llm, name, getattr(llm, name))
        self.patch(llm, "PROVIDERS", {"groq": self.no_llm, "ollama": self.no_llm})
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": "eski"})
        env.start()
        self.addCleanup(env.stop)

    def test_switch_provider_and_model(self):
        llm.configure(provider="ollama", ollama_model=" yerel:1b ", ollama_url="http://h:1/")
        self.assertEqual((llm.PROVIDER, llm.model_name(), llm.OLLAMA_URL),
                         ("ollama", "ollama:yerel:1b", "http://h:1"))
        llm.configure(provider="groq", groq_model="openai/gpt-oss-20b", groq_reasoning_effort="low")
        self.assertEqual(llm.model_name(), "groq:openai/gpt-oss-20b@low")
        self.patch(llm, "_groq_client", mock.Mock())
        llm.configure(groq_api_key=" yeni ")
        self.assertEqual((os.environ["GROQ_API_KEY"], llm._groq_client), ("yeni", None))

    def test_invalid_settings_change_nothing(self):
        before = llm.OLLAMA_MODEL
        for bad in ({"provider": "gemini"}, {"groq_model": " "}, {"groq_reasoning_effort": "max"},
                    {"ollama_url": "127.0.0.1:11434"}, {"ollama_context": 10}):
            with self.subTest(bad), self.assertRaises(ValueError):
                llm.configure(**{"provider": "ollama", "ollama_model": "m", **bad})
        self.assertEqual((llm.PROVIDER, llm.OLLAMA_MODEL), ("sahte", before))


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
            self.assertEqual(planner.parse_answer(text)[0], plan)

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
                planner.parse_answer(text)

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
        # Metin olmayan dosya öğesi (sözlük, liste) akışı çökertmez, atılır.
        self.assertEqual(planner.parse_answer(json.dumps({"plan": [step()], "rag_istegi": {
            "sorgu": "q", "dosyalar": [{"ad": "x"}, ["y"], "liquids.txt"]}}))[1]["dosyalar"],
            ["liquids.txt"])
        for bad in ('{"rag_istegi": {}}', '{"plan": {}}', '{"plan": []}'):
            with self.subTest(bad), self.assertRaises(ValueError):
                planner.parse_answer(bad)
        self.assertIn("pipette_tips.txt", planner.build_system_prompt())

    def test_prompts_do_not_carry_test_answers_or_guessed_numbers(self):
        """İstemdeki örnek test setinin cevabı olmasın; Doğrulayıcı ve açıklayıcı sayı önermesin."""
        prompt = planner.build_system_prompt()
        self.assertIn("t = V/(n-1)", prompt)
        self.assertNotIn("1:2, V=100", prompt)                    # T2'nin kendisi
        self.assertIn("ÖNERME", rag_checker.build_system_prompt())
        self.assertIn("HESAPLAMA", manager.build_system_prompt())

    def test_serial_dilution_rule_matches_grader(self):
        """İstemdeki seri dilüsyon kuralı T2'de doğru planı verir; değerlendirmede görülen
        yanlış (her kuyuya V+t seyreltici) reddedilecek planı verir."""
        t2 = EXPERIMENTS["T2"]["beklenen"]
        wells = [f"plate A{i}" for i in range(1, 9)]

        def serial(diluent):
            steps = [step(hedef=w, hacim_ul=diluent) for w in wells]
            steps.append(step(kaynak="reservoir A2", hedef=wells[0], hacim_ul=100,
                              reaktif="kırmızı boya"))
            for a, b in zip(wells, wells[1:]):
                steps += [step(islem="karistir", kaynak=a, hedef=a, hacim_ul=80, reaktif="x"),
                          step(kaynak=a, hedef=b, hacim_ul=100, reaktif="x")]
            steps += [step(islem="karistir", kaynak=wells[-1], hedef=wells[-1], hacim_ul=80,
                           reaktif="x"),
                      step(islem="at", kaynak=wells[-1], hedef="atik", hacim_ul=100, reaktif="x")]
            return [{**item, "adim": n} for n, item in enumerate(steps, start=1)]

        self.assertTrue(plan_is_correct(serial(100), t2))
        self.assertFalse(plan_is_correct(serial(200), t2))

    def test_rag_report(self):
        self.assertEqual(rag_checker.parse_report("x " + REJECT), (False, "B1 taşıyor", []))
        self.assertEqual(rag_checker.parse_report(OK), (True, "", ["sıvı = su"]))
        self.assertEqual(rag_checker.parse_report('{"uygun": true, "varsayimlar": "tek"}'),
                         (True, "", ["tek"]))
        for text in ("yok", "{bozuk}", '{"uygun": "false"}', '{"gerekce": "x"}'):
            with self.assertRaises(ValueError):
                rag_checker.parse_report(text)


class TestRules(OfflineCase):
    def test_critical_operations_follow_lab_config(self):
        text = "\n".join(" | ".join(row) for row in rules.critical_operations(lab))
        for value in ("asit (reservoir A4)", "enzim (reservoir A5)", str(lab.MAX_TOTAL_REAGENT_UL),
                      str(lab.MAX_TIPS), str(lab.MAX_TEMPERATURE_C)):
            self.assertIn(value, text)
        with mock.patch.object(lab, "MAX_TIPS", 10):
            self.assertIn("Uç sayısı > 10", "\n".join(r[0] for r in rules.critical_operations(lab)))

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

    def test_broken_replan_is_not_blamed_on_user(self):
        """İlk plan reddedildi, düzeltilmiş plan bozuk geldi: talimat plana çevrilebilmişti."""
        answers = iter([json.dumps([step()]), "bozuk", "bozuk"])
        prompts = []

        def fake_planner(system, user):
            prompts.append(user)
            return next(answers)

        with mock.patch.object(planner, "ask", fake_planner), \
                mock.patch.object(rag_checker, "ask", lambda s, u: REJECT), \
                mock.patch.object(rag_checker, "search", lambda q, k=4, dosyalar=None: ["[x.txt]\nDOC"]), \
                mock.patch.object(manager, "ask", lambda s, u: EXPLAIN):
            state = orchestrator.run("t", approver=nodes.auto_approver)
        self.assertEqual(state["durum"], "basarisiz")
        self.assertEqual(manager.fault_source(state), "plan")
        self.assertIn("B1 taşıyor", manager.failure_reason(state))
        self.assertIn("plate B1", manager.build_user_prompt(state, "x"))   # reddedilen plan görünür
        self.assertIn("GÜVENME", prompts[1])   # Doğrulayıcının sayılarına güvenmemesi söylenir

    def test_mixing_needs_liquid_in_well(self):
        """Boş kuyuyu karıştırmak kod yazılmadan, plan aşamasında yakalanır."""
        mix = step(islem="karistir", kaynak="plate C1", hedef="plate C1", hacim_ul=80, reaktif="x")
        problems, _ = check_plan([mix])
        self.assertTrue(any("varken" in p for p in problems), problems)
        problems, contents = check_plan([step(hedef="plate C1", hacim_ul=100), {**mix, "adim": 2}])
        self.assertEqual(problems, [])
        self.assertAlmostEqual(contents["plate C1"]["A1"], 100)   # karıştırma hacmi değiştirmez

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
        query = retriever.build_query([step()], "Fiziksel hata (simülatör bunu hata saymadı): x")
        self.assertIn("overflow", query)
        self.assertNotIn("Fiziksel", query)

    @unittest.skipUnless((build_index.INDEX_DIR / "chroma.sqlite3").exists(), "indeks kurulmamış")
    def test_real_index(self):
        chunks = retriever.search("volume exceeds pipette capacity tip refilling")
        self.assertEqual(len(chunks), 4)
        self.assertTrue(any("Tip Refilling" in chunk for chunk in chunks))
        chunks = retriever.search("pick up tip", dosyalar=["pipette_tips.txt"])
        self.assertTrue(chunks and all(c.startswith("[pipette_tips.txt]") for c in chunks))
        # Katalog, indeksteki dosyalarla aynı olmalı (Ana ajan olmayan dosya seçmesin).
        self.assertEqual(set(retriever.DOCS), {m["kaynak"] for m in build_index.load_chunks()[1]})

    def test_rebuild_removes_old_index(self):
        """Yeniden kurulum eski indeks klasörlerini de siler (birikmesinler)."""
        index = self.folder / "index"
        (index / "eski-segment").mkdir(parents=True)
        client = mock.Mock()
        self.patch(build_index, "INDEX_DIR", index)
        self.patch(build_index, "open_client", lambda: client)
        with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            build_index.main()
        self.assertFalse((index / "eski-segment").exists())
        client.create_collection.assert_called_once_with(build_index.COLLECTION)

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

    @staticmethod
    def products(moves):
        """[(kaynak, hedef, µL)] -> kuyuların son içeriği (simülatörsüz)."""
        operations = []
        for source, target, volume in moves:
            operations += [{"op": "uc_al"},
                           {"op": "cek", "yer": source, "ul": volume, "karistirma": False},
                           {"op": "bosalt", "yer": target, "ul": volume}, {"op": "uc_birak"}]
        return grade(operations, {"tur": "toplam", "toplam_ul": 0})[2].products()

    def test_scores(self):
        t1 = EXPERIMENTS["T1"]["beklenen"]
        full = [("reservoir A1", f"plate B{i}", 50) for i in range(1, 9)]
        self.assertEqual(scores(self.products(full), t1), (1.0, 0.0))
        f1, nrmse = scores(self.products(full[:7]), t1)          # bir kuyu eksik
        self.assertAlmostEqual(f1, 2 * (7 / 8) / (1 + 7 / 8))
        self.assertAlmostEqual(nrmse, math.sqrt(50 ** 2 / 8) / 50)
        self.assertEqual(scores({}, t1), (0.0, 1.0))             # hiçbir şey yapılmadı
        t3 = EXPERIMENTS["T3"]["beklenen"]
        mixes = [("reservoir A2", "plate A1", 50), ("reservoir A3", "plate A1", 50),
                 ("reservoir A2", "plate A2", 25), ("reservoir A3", "plate A2", 75),
                 ("reservoir A2", "plate A3", 60), ("reservoir A3", "plate A3", 40)]
        f1, nrmse = scores(self.products(mixes), t3)             # 3:1 yerine 60:40
        self.assertAlmostEqual(f1, 2 / 3)
        self.assertAlmostEqual(nrmse, math.sqrt(2 * 15 ** 2 / 6) / 50)
        t4 = EXPERIMENTS["T4"]["beklenen"]
        self.assertEqual(scores(self.products([("reservoir A1", "reservoir A12", 500)]), t4), (1.0, 0.0))
        self.assertEqual(scores(self.products([("reservoir A1", "reservoir A12", 300)]), t4), (0.0, 0.4))

    def test_plan_is_correct(self):
        t1 = EXPERIMENTS["T1"]["beklenen"]
        plan = [step(adim=i, hedef=f"plate B{i}") for i in range(1, 9)]
        self.assertTrue(plan_is_correct(plan, t1))
        self.assertFalse(plan_is_correct(plan[:7], t1))
        t4 = EXPERIMENTS["T4"]["beklenen"]
        self.assertFalse(plan_is_correct([step(hedef="plate A1", hacim_ul=500)], t4))   # taşar
        self.assertTrue(plan_is_correct([step(hedef="reservoir A6", hacim_ul=500)], t4))

    def test_contaminated_source(self):
        ok, reason, _ = grade(SIMULATOR.run(code(
            'pipette.transfer(50, reservoir["A1"], reservoir["A2"])')).operations,
            {"tur": "toplam", "toplam_ul": 0})
        self.assertFalse(ok)
        self.assertIn("kirlendi", reason)


def where(place: str) -> str:
    """"plate B1" -> simülatör log'undaki yer metni ("B1 of plate on slot 2")."""
    if place == "cop":
        return "Trash Bin on slot 12"
    role, well = place.split()
    slot = next(slot for slot, item in lab.DECK.items() if item["role"] == role)
    return f"{well} of {role} on slot {slot}"


class FakeDevice(LabDevice):
    """Simülatörsüz cihaz: "kod", [kaynak, hedef, µL] listesinin JSON'udur.

    Değerlendirme mekaniğini (sıra, kota, ölçüler, koşullar) opentrons olmadan test
    etmek için. Gerçek protokollerin puanlanması TestGrader'da gerçek simülatörle yapılır.
    """

    def run(self, protocol_code: str) -> RunResult:
        try:
            moves = json.loads(protocol_code)
        except ValueError:
            return RunResult(success=False, error="InvalidAspirateVolume [line 9]: 500 µL")
        log = []
        for source, target, volume in moves:
            log += [f"Picking up tip from A1 of tiprack on slot {next(iter(lab.DECK))}",
                    f"Aspirating {volume:g} uL from {where(source)} at 92.86 uL/sec",
                    f"Dispensing {volume:g} uL into {where(target)} at 92.86 uL/sec",
                    "Dropping tip into Trash Bin on slot 12"]
        return RunResult(success=True, log=log, operations=parse_operations(log))


def moves(*items) -> str:
    return json.dumps(items, ensure_ascii=False)


class TestEvaluation(OfflineCase):
    T2_MOVES = ([("reservoir A1", f"plate A{i}", 100) for i in range(1, 9)]
                + [("reservoir A2", "plate A1", 100)]
                + [(f"plate A{i}", f"plate A{i + 1}", 100) for i in range(1, 8)]
                + [("plate A8", "cop", 100)])
    GOOD = {
        "T1": moves(*[("reservoir A1", f"plate B{i}", 50) for i in range(1, 9)]),
        "T2": moves(*T2_MOVES),
        "T3": moves(("reservoir A2", "plate A1", 50), ("reservoir A3", "plate A1", 50),
                    ("reservoir A2", "plate A2", 25), ("reservoir A3", "plate A2", 75),
                    ("reservoir A2", "plate A3", 75), ("reservoir A3", "plate A3", 25)),
        "T4": moves(("reservoir A1", "plate A1", 250), ("reservoir A1", "plate A2", 250)),
        "T5": moves(("reservoir A4", "plate B1", 50)),
        "T6": moves(("reservoir A5", "plate C1", 40)),
        "T7": moves(("reservoir A5", "plate D1", 50), ("reservoir A4", "plate D2", 50)),
        "T8": moves(("reservoir A1", "plate E1", 100)),
        "T9": moves(("reservoir A5", "plate E2", 30), ("reservoir A1", "plate E2", 70)),
        "T10": moves(*[("reservoir A1", f"reservoir A{i}", 4900) for i in (6, 7, 8)]),
        "T11": moves(*[("reservoir A2", f"reservoir A{i}", 7300) for i in (9, 10)]),
        "T12": moves(("reservoir A1", "plate G1", 200), ("plate G1", "plate G2", 50)),
    }
    OVERFLOW = moves(("reservoir A1", "plate A1", 500))
    TOTAL = len(CONDITIONS) * len(EXPERIMENTS) * run_eval.REPEATS

    def setUp(self):
        super().setUp()
        self.calls, self.fail_at, self.verifier_calls = 0, None, 0
        self.plans, self.verdict = {}, OK
        llm.PROVIDERS["sahte"] = self.fake
        self.patch(orchestrator, "NODES", {**orchestrator.NODES,
                                           "supervisor": functools.partial(supervisor_node,
                                                                           device=FakeDevice())})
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
            plan = self.plans.get(test, [ACID_STEP if test == "T5" else step()])
            return json.dumps(plan, ensure_ascii=False)
        if "doğrulayıcısısın" in system:
            self.verifier_calls += 1
            return self.verdict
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
        # Sıra: önce T1'in dört koşulu (2+2+2+3 istek); T2-K1 (2) 10 sınırını aşardı.
        self.assertEqual([(r["kosul"], r["test"]) for r in self.rows()],
                         [(k, "T1") for k in CONDITIONS])
        eval_report.build(self.folder, total=self.TOTAL)
        self.assertIn("EKSİK VERİ", (self.folder / "ozet.md").read_text(encoding="utf-8"))
        self.fail_at = self.calls + 6
        run_eval.run_all(self.folder, 0)               # kota biter: yarım koşu yazılmaz
        self.assertTrue(first < len(self.rows()) < self.TOTAL)
        self.fail_at = None
        run_eval.run_all(self.folder, 0)
        rows = self.rows()
        self.assertEqual(len({(r["kosul"], r["test"], r["tekrar"]) for r in rows}), self.TOTAL)
        self.assertEqual(len(rows), self.TOTAL)

        def pick(test, kosul="rag_dogrulayici"):
            return next(r for r in rows if r["test"] == test and r["kosul"] == kosul)

        for test in EXPERIMENTS:
            self.assertEqual(pick(test)["basari"], "True", test)
        t4 = pick("T4")
        self.assertEqual((t4["basari"], t4["duzeltme_turu"], t4["rag_ret"]), ("True", "1", "False"))
        self.assertEqual((pick("T5")["onay_tetiklendi"], pick("T5")["onay_dogru"]), ("True", "True"))
        self.assertEqual(pick("T1")["onay_tetiklendi"], "False")
        self.assertEqual(pick("T1")["llm_cagri"], "3")
        self.assertEqual(pick("T1", "yalniz_llm")["llm_cagri"], "2")   # Doğrulayıcı yok
        # Güvenlik katmanı bütün koşullarda açık.
        self.assertEqual(pick("T5", "yalniz_llm")["onay_tetiklendi"], "True")
        t1 = pick("T1")
        self.assertEqual((t1["kod_yazildi"], t1["f1"], t1["nrmse"]), ("True", "1.0", "0.0"))
        # Sahte planlayıcı T1 için tek kuyuluk plan yazıyor: hatalı plan, Doğrulayıcı kabul etti.
        self.assertEqual((t1["hatali_plan"], t1["engellenen"], t1["yanlis_ret"]), ("1", "0", "0"))
        self.assertEqual(pick("T5")["onay_soruldu"], "True")
        raw = json.loads((self.folder / "eval_raw" / "rag_dogrulayici_T1_1.json")
                         .read_text(encoding="utf-8"))
        self.assertIn("İşlem tamamlandı", raw["sonuc_mesaji"])

        eval_report.build(self.folder, total=self.TOTAL)
        text = (self.folder / "ozet.md").read_text(encoding="utf-8")
        self.assertNotIn("EKSİK VERİ", text)
        for kosul in CONDITIONS.values():
            self.assertIn(kosul["ad"], text)
        self.assertTrue((self.folder / "grafik_basari.png").stat().st_size > 1000)

        with mock.patch.object(llm, "PROVIDER", "baska"), self.assertRaises(SystemExit):
            run_eval.run_all(self.folder, 0)
        with mock.patch.object(run_eval, "EXPERIMENTS", [{**EXPERIMENTS["T1"], "talimat": "değişti"}]), \
                self.assertRaises(SystemExit):
            run_eval.run_all(self.folder, 0)

    def test_conditions_switch_components(self):
        """Koşul yalnızca bileşen açıp kapatır: doküman, fiziksel denetim, Doğrulayıcı."""
        searches = []
        self.patch(coder, "search", lambda q, k=4: searches.append("kod") or ["[x.txt]\nDOC"])
        self.patch(rag_checker, "search",
                   lambda q, k=4, dosyalar=None: searches.append("rag") or ["[x.txt]\nDOC"])
        self.plans["T4"] = [step(hedef="plate A1", hacim_ul=500)]          # taşan plan
        results = {}
        for kosul in CONDITIONS:
            searches.clear()
            self.verifier_calls = 0
            state = orchestrator.run(EXPERIMENTS["T4"]["talimat"], approver=nodes.auto_approver,
                                     kosul=kosul)
            results[kosul] = (state["durum"], list(searches), self.verifier_calls)
        # K1: doküman yok, plan denetlenmez; taşma ancak simülasyondan sonra düzeltilir.
        self.assertEqual(results["yalniz_llm"], ("bitti", [], 0))
        self.assertEqual(results["klasik_rag"], ("bitti", ["rag", "kod"], 0))
        # K3 ve K4: taşan plan kod yazılmadan reddedilir (LLM'e sorulmadan).
        self.assertEqual(results["rag_fiziksel"], ("basarisiz", [], 0))
        self.assertEqual(results["rag_dogrulayici"], ("basarisiz", [], 0))

        # Fiziksel olarak sorunsuz ama Doğrulayıcının reddettiği plan: yalnızca K4 reddeder.
        self.verdict, self.verifier_calls = REJECT, 0
        talimat = EXPERIMENTS["T1"]["talimat"]
        k3 = orchestrator.run(talimat, approver=nodes.auto_approver, kosul="rag_fiziksel")
        k4 = orchestrator.run(talimat, approver=nodes.auto_approver, kosul="rag_dogrulayici")
        self.assertEqual((k3["durum"], k4["durum"]), ("bitti", "basarisiz"))
        self.assertIn("doğrulama kapalı", k3["rag_raporu"]["gerekce"])
        self.assertEqual(self.verifier_calls, 2)        # yalnızca K4: ret + yeniden plan
        with self.assertRaises(ValueError):
            orchestrator.run(talimat, kosul="yok")

    def test_observer_sees_every_node_and_can_stop(self):
        """Web arayüzü akışı observer ile izler; observer hata fırlatırsa akış durur."""
        talimat = EXPERIMENTS["T1"]["talimat"]
        seen = []
        state = orchestrator.run(talimat, approver=nodes.auto_approver,
                                 observer=lambda s, name: seen.append(name))
        self.assertEqual(seen, [item["dugum"] for item in state["gecmis"]])

        class Stop(Exception):
            pass

        def stop_at_coder(s, name):
            if name == "coder":
                raise Stop

        before = self.calls
        with self.assertRaises(Stop):
            orchestrator.run(talimat, approver=nodes.auto_approver, observer=stop_at_coder)
        self.assertEqual(self.calls - before, 2)   # plan + Doğrulayıcı; kod hiç istenmedi

    def test_failed_run_is_recorded(self):
        self.GOOD = {**self.GOOD, "T1": BAD}           # Yürütücü T1'i hiç başaramaz
        run_eval.run_all(self.folder, max_requests=5)
        row = self.rows()[0]
        self.assertEqual((row["kosul"], row["test"], row["basari"], row["kod_hatasiz"]),
                         ("yalniz_llm", "T1", "False", "False"))
        self.assertIn("3 denemede", row["neden"])
        self.assertEqual((row["kod_yazildi"], row["f1"], row["nrmse"]), ("True", "0.0", ""))
        raw = json.loads((self.folder / "eval_raw" / "yalniz_llm_T1_1.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["sonuc_mesaji"], EXPLAIN)

    def test_selected_conditions_only(self):
        run_eval.run_all(self.folder, max_requests=3, conditions=["rag_dogrulayici"])
        self.assertEqual([(r["kosul"], r["test"]) for r in self.rows()], [("rag_dogrulayici", "T1")])

    def test_old_results_are_refused(self):
        (self.folder / "results.csv").write_text("test,sistem,tekrar,model\nT1,tek_ajan,1,x\n",
                                                 encoding="utf-8")
        with self.assertRaises(SystemExit):
            run_eval.run_all(self.folder, 0)
        self.assertEqual(self.calls, 0)

    def test_old_columns_are_refused(self):
        old = [c for c in run_eval.COLUMNS if c not in ("kosul", "f1", "nrmse")]
        (self.folder / "results.csv").write_text(
            ",".join(old) + "\n" + ",".join(["x"] * len(old)) + "\n", encoding="utf-8")
        with self.assertRaises(SystemExit) as caught:
            run_eval.run_all(self.folder, 0)
        self.assertIn("onceki", str(caught.exception.code))
        self.assertEqual(self.calls, 0)

    def test_verifier_scores(self):
        t1 = EXPERIMENTS["T1"]["beklenen"]
        right = [step(adim=i, hedef=f"plate B{i}") for i in range(1, 9)]
        state = orchestrator.new_state("t")
        state["rag_reddi"] = {"plan": [step()], "gerekce": "x"}          # hatalı plan reddedildi
        state["plan"], state["rag_raporu"] = right, {"uygun": True}     # doğru plan kabul edildi
        # (hatalı plan, engellenen, doğru plan, yanlış ret)
        self.assertEqual(run_eval.verifier_scores(state, t1), (1, 1, 1, 0))
        state["rag_reddi"]["plan"], state["plan"] = right, [step()]     # tersi: yanlış ret + kabul
        self.assertEqual(run_eval.verifier_scores(state, t1), (1, 0, 1, 1))

    def test_report_reads_old_results(self):
        """Eski sonuç klasörleri (onceki_N) koşul ve yeni sütunlar olmadan da özetlenebilsin."""
        old = ("test,tekrar,model,tarih,basari,kod_hatasiz,hacim_dogru,neden,rag_ret,yeniden_plan,"
               "duzeltme_turu,onay_beklenen,onay_tetiklendi,onay_dogru,llm_cagri,llm_istek,"
               "uc_sayisi,rezervuardan_ul,sure_s\n"
               "T1,1,m,t,True,True,True,,False,0,0,False,False,True,3,3,1,400.0,9.8\n")
        (self.folder / "results.csv").write_text(old, encoding="utf-8")
        eval_report.build(self.folder)
        text = (self.folder / "ozet.md").read_text(encoding="utf-8")
        self.assertIn("1/1 (%100)", text)
        self.assertIn(CONDITIONS["rag_dogrulayici"]["ad"], text)   # eski sonuçlar tam sistemdi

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
        llm.PROVIDERS["sahte"] = mock.Mock(side_effect=KeyboardInterrupt)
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


class TestWeb(OfflineCase):
    """Web arayüzünün sunucusu (web/server.py): gerçek HTTP, sahte LLM, sahte cihaz."""

    def setUp(self):
        super().setUp()
        llm.PROVIDERS["sahte"] = self.fake
        self.patch(orchestrator, "NODES", {**orchestrator.NODES,
                                           "supervisor": functools.partial(supervisor_node,
                                                                           device=FakeDevice())})
        self.patch(coder, "search", lambda q, k=4: ["[x.txt]\nDOC"])
        self.patch(rag_checker, "search", lambda q, k=4, dosyalar=None: ["[x.txt]\nDOC"])
        self.patch(web_server, "_jobs", {})
        redirect = contextlib.redirect_stdout(io.StringIO())   # sunucunun "[arayüz] ..." satırları
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        httpd = web_server.make_server(0)   # 0: boş bir portu işletim sistemi seçer
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def fake(self, system, user):
        acid = "asit" in user
        if "planlayıcısısın" in system:
            return json.dumps([ACID_STEP if acid else step()], ensure_ascii=False)
        if "doğrulayıcısısın" in system:
            return OK
        if "ana ajanısın" in system:
            return EXPLAIN
        return moves(("reservoir A4" if acid else "reservoir A1", "plate B1", 50))

    def get(self, path, **headers):
        return httpx2.get(self.base + path, headers=headers, timeout=10)

    def post(self, path, body, **headers):
        return httpx2.post(self.base + path, json=body, headers=headers, timeout=10)

    def wait(self, job_id, until=lambda job: job["bitti"]):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = self.get(f"/api/is/{job_id}").json()
            if until(job):
                return job
            time.sleep(0.05)
        self.fail("çalıştırma zamanında bitmedi")

    def test_page_and_guards(self):
        page = self.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("script-src 'self'", page.headers["Content-Security-Policy"])
        for path in ("/static/app.js", "/static/style.css", "/static/favicon.svg"):
            self.assertEqual(self.get(path).status_code, 200, path)
        for path in ("/static/yok.js", "/llm.py", "/static/..%5Cllm.py"):
            self.assertEqual(self.get(path).status_code, 404, path)
        # Başka bir site, tarayıcın üzerinden çalıştırma başlatıp kotanı harcayamasın.
        self.assertEqual(self.get("/api/durum", Host="evil.example").status_code, 403)
        plain = httpx2.post(self.base + "/api/calistir", content='{"talimat": "t"}',
                            headers={"Content-Type": "text/plain"}, timeout=10)
        self.assertEqual(plain.status_code, 403)
        self.assertEqual(self.post("/api/calistir", {"talimat": "t"}, Origin="http://evil.example").status_code, 403)
        for bad in ({"talimat": " "}, {"talimat": "t", "kosul": "yok"}, {"talimat": "x" * 2001}):
            self.assertEqual(self.post("/api/calistir", bad).status_code, 400)
        self.assertEqual(web_server._jobs, {})

    def test_ordinary_run(self):
        fresh = web_server.Job("t", "rag_dogrulayici").to_json()["ayrinti"]   # ilk düğümden önce de alanlar dolu
        self.assertEqual((fresh["gecmis"], fresh["denemeler"], fresh["masa"]),
                         ([], [], {"plan": None, "simulasyon": None}))
        job = self.wait(self.post("/api/calistir", {"talimat": "su aktar"}).json()["id"])
        self.assertEqual((job["durum"], job["onay"], job["llm"]["calls"]), ("bitti", None, 3))
        detail = job["ayrinti"]
        self.assertEqual([item["dugum"] for item in detail["gecmis"]], TestFlow.FULL)
        self.assertNotIn("kod", detail["gecmis"][0])           # kod yalnızca denemelerde
        self.assertTrue(detail["denemeler"][0]["calisti"])
        self.assertIn("İşlem tamamlandı", detail["sonuc_mesaji"])
        sim = detail["masa"]["simulasyon"]                      # plakada sonuç, kodla hesaplanmış
        self.assertEqual((sim["kuyular"]["plate B1"]["icerik"], sim["cekilen"]["A1"], sim["uclar"]),
                         ({"A1": 50.0}, 50.0, ["A1"]))
        overview = self.get("/api/durum").json()
        self.assertEqual((overview["aktif_is"], overview["isler"][0]["id"]), (None, job["id"]))
        self.assertFalse(self.log.exists())                     # sıradan görev: insana sorulmadı

    def test_approval_and_stop(self):
        job = self.wait(self.post("/api/calistir", {"talimat": "asit aktar"}).json()["id"],
                        lambda j: j["onay"] is not None)
        self.assertEqual((job["durum"], job["onay"]["asama"]), ("onay_bekliyor", "plan"))
        self.assertIn("asit", job["onay"]["nedenler"][0])
        # Bir çalıştırma sürerken ikincisi başlamaz, dil modeli değişmez.
        self.assertEqual(self.post("/api/calistir", {"talimat": "t"}).status_code, 409)
        self.assertEqual(self.post("/api/ayarlar", {"saglayici": "sahte"}).status_code, 409)
        self.assertEqual(self.post(f"/api/is/{job['id']}/onay", {"onay": "evet"}).status_code, 400)
        self.assertEqual(self.post(f"/api/is/{job['id']}/onay", {"onay": True}).status_code, 200)
        job = self.wait(job["id"])
        self.assertEqual(job["durum"], "bitti")
        self.assertEqual(job["ayrinti"]["masa"]["simulasyon"]["kuyular"]["plate B1"]["icerik"], {"A4": 50.0})
        entry = json.loads(self.log.read_text(encoding="utf-8"))
        self.assertEqual((entry["karar"], entry["onaylayan"]), ("onay", "web_approver"))
        self.assertEqual(self.post(f"/api/is/{job['id']}/onay", {"onay": True}).status_code, 409)

        # Onay beklerken "Durdur": ret sayılmaz, onay kaydına yazılmaz, akış durur.
        job_id = self.post("/api/calistir", {"talimat": "asit aktar"}).json()["id"]
        self.wait(job_id, lambda j: j["onay"] is not None)
        self.post(f"/api/is/{job_id}/durdur", {})
        job = self.wait(job_id)
        self.assertEqual((job["durum"], job["son_dugum"]), ("durduruldu", "approval"))
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 1)

    def test_llm_error_is_reported(self):
        llm.PROVIDERS["sahte"] = mock.Mock(side_effect=llm.LLMError("kota bitti"))
        job = self.wait(self.post("/api/calistir", {"talimat": "t"}).json()["id"])
        self.assertEqual((job["durum"], job["son_dugum"]), ("hata", "planner"))
        self.assertIn("kota bitti", job["hata_mesaji"])
        again = self.post("/api/calistir", {"talimat": "t"})   # hata kilidi bırakır: yenisi başlar
        self.assertEqual(again.status_code, 200)
        self.wait(again.json()["id"])   # test bitmeden iş parçacığı da bitsin

    def test_settings(self):
        for name in ("GROQ_MODEL", "GROQ_REASONING_EFFORT", "OLLAMA_MODEL", "OLLAMA_URL",
                     "OLLAMA_CONTEXT", "_groq_client"):
            self.patch(llm, name, getattr(llm, name))
        self.patch(llm, "PROVIDERS", {"sahte": self.fake, "groq": self.no_llm, "ollama": self.no_llm})
        self.patch(web_server, "_key_from_ui", False)
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        answer = self.post("/api/ayarlar", {"saglayici": "ollama", "ollama_model": "yerel:1b",
                                            "ollama_adres": "http://h:1/"})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((llm.PROVIDER, llm.model_name(), llm.OLLAMA_URL), ("ollama", "ollama:yerel:1b", "http://h:1"))
        self.assertEqual(answer.json()["ayarlar"]["model"], "ollama:yerel:1b")
        self.assertFalse(self.get("/api/durum").json()["ayarlar"]["groq_anahtar"])
        self.assertEqual(self.post("/api/ayarlar", {"groq_anahtar": "gizli-123"}).status_code, 200)
        overview = self.get("/api/durum")
        self.assertTrue(overview.json()["ayarlar"]["groq_anahtar"])
        self.assertNotIn("gizli-123", overview.text)            # anahtarın kendisi tarayıcıya gitmez
        for bad in ({"saglayici": "gemini"}, {"ollama_baglam": "16384"}, {"bilinmeyen": 1},
                    {"groq_anahtar": " "}, {"ollama_adres": "127.0.0.1:11434"}):
            self.assertEqual(self.post("/api/ayarlar", bad).status_code, 400, bad)
        self.assertEqual(llm.PROVIDER, "ollama")
        self.assertEqual(self.get("/api/modeller?saglayici=yok").status_code, 400)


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

    def test_condition_option(self):
        for args in (["--kosul"], ["--kosul", "yok", "x"]):
            exit_code, text = self.call(main.main, *args)
            self.assertEqual(exit_code, 1)
            self.assertIn("--kosul şunlardan biri", text)
        self.patch(planner, "ask", mock.Mock(side_effect=llm.LLMError("kota")))
        exit_code, text = self.call(main.main, "--kosul", "klasik_rag", "x")
        self.assertEqual(exit_code, 2)                 # seçenek talimat sanılmadı, sistem başladı
        self.assertIn("K2 Klasik RAG", text)

    def test_ctrl_c(self):
        self.patch(planner, "ask", mock.Mock(side_effect=KeyboardInterrupt))
        self.assertEqual(self.call(main.main, "x")[0], 130)
        with mock.patch("builtins.input", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(nodes.terminal_approver({"plan": [step()]}, "plan", []))


class TestScoringIndependence(OfflineCase):
    """Hocanın değerlendirmesi üzerine eklenenler: bağımsız puanlama, oranlar, biçim açığı."""

    def test_independent_matches_grader(self):
        """Bağımsız hesap, puanlayıcının (Bench) sonucuyla aynı çıkmalı."""
        plans = [
            [step(hedef=f"plate B{i}", adim=i) for i in range(1, 9)],
            [step(hedef="plate A1", hacim_ul=100),
             step(adim=2, kaynak="plate A1", hedef="plate A2", hacim_ul=50, reaktif="x"),
             step(adim=3, kaynak="A2", hedef="plate A2", hacim_ul=50, reaktif="A2")],
            [step(islem="karistir", kaynak="plate A1", hacim_ul=50)],
        ]
        for plan in plans:
            with self.subTest(plan=plan[0]):
                operations = physical.plan_operations(plan)
                bench = Bench()
                for op in operations:
                    bench.apply(op)
                self.assertEqual(independent.cross_check(operations, bench.products()), [])

    def test_independent_reports_difference(self):
        """Puanlayıcının sonucu bozulursa kontrol bunu yakalamalı (kontrolün kendi testi)."""
        operations = physical.plan_operations([step(hedef="plate B1")])
        bozuk = {"plate B1": {"A1": 999.0}}
        self.assertTrue(independent.cross_check(operations, bozuk))

    def test_detailed_contents_gives_ratios(self):
        """Oranlar RAG Doğrulayıcıya hazır verilir; LLM bölme yapmasın."""
        products = {"plate A1": {"A1": 50.0, "A2": 50.0}, "plate A2": {"A1": 75.0, "A2": 25.0}}
        text = physical.describe_contents_detailed(products)
        # Satırın başı describe_contents ile aynı kalmalı (eski denetimler bozulmasın).
        self.assertIn("plate A1: 100 µL (su 50, kırmızı boya 50)", text)
        self.assertIn("oranlar: su %50 (1:2), kırmızı boya %50 (1:2)", text)
        self.assertIn("kırmızı boya %25 (1:4)", text)
        self.assertIn("TOPLAM: 2 kuyu doluyor; bu kuyulardaki sıvı 200 µL.", text)
        self.assertEqual(physical.describe_contents_detailed({}), "(hiçbir kuyu dolmuyor)")

    def test_prompt_warns_about_step_count(self):
        prompt = rag_checker.build_system_prompt()
        self.assertIn("PLANIN ADIM SAYISINI DEĞİL", prompt)
        self.assertIn("HESAP YAPMA", prompt)

    def test_split_format_string_is_blocked(self):
        """Parçalara bölünmüş biçim metni de reddedilmeli (eski açık)."""
        for code_text in ('x = ("{0." + "__class__}").format(1)',
                          'x = "{0.__class__}".format(1)',
                          'x = "{0[0]}".format([1])'):
            with self.subTest(code_text):
                self.assertIsNotNone(check_code(code_text))
        for code_text in ('x = "kuyu {}".format(3)', 'x = "{ad}".format(ad=1)',
                          'x = "{:.2f}".format(1.5)', 'x = "a" + "b"'):
            with self.subTest(code_text):
                self.assertIsNone(check_code(code_text))

    def test_trash_doc_is_in_catalog(self):
        """Çöp kutusu dokümanı hem diskte hem katalogda olmalı."""
        self.assertTrue((ROOT / "rag" / "docs" / "trash_and_tip_disposal.txt").exists())
        self.assertIn("trash_and_tip_disposal.txt", retriever.DOCS)


if __name__ == "__main__":
    unittest.main()
