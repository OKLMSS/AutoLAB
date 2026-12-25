"""
safety/code_check.py - LLM'in yazdığı kodu ÇALIŞTIRMADAN önce tarar.

Bir protokolün dosya okumaya, internete çıkmaya ya da başka program
çalıştırmaya ihtiyacı yoktur. Kodu çalıştırmadan, yalnızca yapısına (AST:
soyut sözdizimi ağacı) bakarak böyle kodları reddediyoruz.

Yaklaşım: tehlikeli her şeyi saymaya çalışmak yerine (mutlaka biri unutulur)
modüllerde yalnızca İZİN VERİLENLERİ geçiriyoruz. Opentrons modüllerinden
alınabilecek adlar büyük harfle başlar (ProtocolContext, Point, ALL ...); küçük
harfli adlar (enum, core ...) başka modüllere, oradan dosya sistemine açılır.

DİKKAT: Bu tam bir güvenlik kafesi (sandbox) değildir. Bilinen yolları kapatır,
belleği dolduran kodu ya da henüz bilinmeyen bir yolu durduramaz.
"""

import ast
import re

# "import math" gibi bütünüyle alınabilen, başka modüle açılmayan modüller
SAFE_MODULES = {"math", "itertools"}
# Yalnızca büyük harfle başlayan adları alınabilen modüller
CLASS_ONLY_MODULES = {"opentrons.protocol_api", "opentrons.types", "typing"}
# "from opentrons import ..." ile alınabilenler
OPENTRONS_MODULES = {"protocol_api", "types"}

FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "input", "breakpoint", "help", "exit", "quit",
    "globals", "locals", "vars", "dir", "getattr", "setattr", "delattr", "type",
}
# Çalışan kodun iç yapısına (frame, traceback, code nesnesi) açılan öznitelikler
FORBIDDEN_PREFIXES = ("_", "f_", "gi_", "cr_", "ag_", "tb_", "co_")


def check_code(code: str) -> str | None:
    """Sorun yoksa None, varsa Kodlayıcının anlayacağı bir açıklama döndürür."""
    try:
        tree = ast.parse(code)
        nodes = list(ast.walk(tree))
    except SyntaxError:
        return None  # söz dizimi hatasını simülatör satırıyla birlikte bildirir
    except (ValueError, RecursionError, MemoryError) as exc:
        return f"Kod okunamadı: {exc}"

    modules = module_names(nodes)
    # protocol_api.ProtocolContext gibi doğru kullanımlardaki modül adları
    safe_uses = set()
    for node in nodes:
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in modules
            and node.attr[:1].isupper()
        ):
            safe_uses.add(id(node.value))

    for node in nodes:
        problem = check_node(node)
        if isinstance(node, ast.Name) and node.id in modules and id(node) not in safe_uses:
            problem = f"'{node.id}' modülü yalnızca '{node.id}.BüyükHarfliAd' biçiminde kullanılabilir"
        if problem:
            return f"İzin verilmeyen kod [line {getattr(node, 'lineno', '?')}]: {problem}"
    return None


def module_names(nodes: list[ast.AST]) -> set[str]:
    """Kodda opentrons modüllerine verilen adlar ("import types as t" -> "t")."""
    names = set()
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module == "opentrons":
            names |= {alias.asname or alias.name for alias in node.names}
    return names


def check_node(node: ast.AST) -> str | None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name not in SAFE_MODULES:
                return (
                    f"'import {alias.name}'. Yalnızca 'from opentrons import protocol_api' "
                    f"ve {sorted(SAFE_MODULES)} kullanılabilir."
                )
    elif isinstance(node, ast.ImportFrom):
        return check_import_from(node)
    elif isinstance(node, ast.Name):
        # Başı çift alt çizgili adlar (__builtins__, __import__) Python'un içine açılır.
        if node.id in FORBIDDEN_NAMES or (node.id.startswith("__") and node.id != "__name__"):
            return f"'{node.id}' kullanılamaz"
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith(FORBIDDEN_PREFIXES):
            return f"'.{node.attr}' kullanılamaz"
        if node.attr in ("format_map", "mro"):
            return f"'.{node.attr}' kullanılamaz"
    elif isinstance(node, ast.Constant):
        return check_string(string_value(node))
    elif isinstance(node, ast.BinOp):
        # Parçalara bölünmüş metin tek tek denetimden geçiyordu:
        #   ("{0." + "__class__}").format(x)
        # Bu yüzden sabit metin toplamları BİRLEŞTİRİLMİŞ haliyle denetlenir.
        return check_string(string_value(node))
    elif isinstance(node, ast.MatchClass):
        if any(name.startswith("_") for name in node.kwd_attrs):
            return "match içinde alt çizgili öznitelik kullanılamaz"
    elif isinstance(node, ast.keyword):
        if node.arg and node.arg.startswith("__"):
            return f"'{node.arg}=' kullanılamaz"
    return None


# "{0.__class__}" gibi biçim alanları metin içinden nesnenin iç yapısına ulaşır.
# format() yalnızca öznitelik okuyabildiği için kod çalıştırmaya yetmez, ama
# kapatmak kolaydır: süslü parantez içinde "." ya da "[" olan alanları reddediyoruz.
# Sade alanlar ("{}", "{0}", "{ad}", "{:.2f}") serbesttir.
FORMAT_FIELD = re.compile(r"\{[^{}:!]*[.\[][^{}]*[}:!]")


def string_value(node: ast.AST) -> str | None:
    """Sabit metni verir; "a" + "b" gibi sabit toplamlarını birleştirir.

    Metin olmayan düğümlerde None döner. Sadece sabitlerle çalışır: bir değişken
    araya girerse birleştirme yapılmaz.
    """
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = string_value(node.left), string_value(node.right)
        return None if left is None or right is None else left + right
    return None


def check_string(text: str | None) -> str | None:
    """Metin sabitinin içeriğini denetler (None = metin değil ya da sorun yok)."""
    if text is None:
        return None
    if ".__" in text or "[__" in text:
        return "metin içinde '.__' kullanılamaz"
    if FORMAT_FIELD.search(text):
        return "metin içinde öznitelik okuyan biçim alanı kullanılamaz"
    return None


def check_import_from(node: ast.ImportFrom) -> str | None:
    module = node.module or ""
    names = [alias.name for alias in node.names]
    text = f"'from {'.' * node.level}{module} import {', '.join(names)}'"
    if node.level:
        return text
    if module == "__future__":
        return None
    if module == "opentrons":
        return None if set(names) <= OPENTRONS_MODULES else text
    if module in CLASS_ONLY_MODULES:
        return None if all(name[:1].isupper() for name in names) else text
    if module in SAFE_MODULES:
        return None if all(name[:1].isalpha() for name in names) else text
    return text
