"""Comprobaciones de internacionalización (i18n) del panel web.

Verifica sin dependencias externas:
1. Paridad exacta del 100 % de claves entre los diccionarios ``es`` y ``en`` en ``web/js/i18n.js``.
2. Paridad exacta de variables ``{placeholder}`` entre ``es`` y ``en`` para cada clave.
3. Las claves referenciadas en el panel y el overlay existen en ambos idiomas.
4. Ninguna clave contiene cadenas vacías accidentales ni sintaxis de plantilla rota.
"""
from __future__ import annotations


from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
I18N_FILE = ROOT / "web" / "js" / "i18n.js"
HTML_FILE = ROOT / "dashboard.html"
JS_DIR = ROOT / "web" / "js"

PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
# Captura llamadas literales t("clave") o t('clave') evitando falsos positivos en métodos como .split("...").
T_CALL_RE = re.compile(r"""(?<![.\w$])t\(\s*(['"])([a-zA-Z0-9_.-]+)\1""")
# Captura también claves literales de arreglos de catálogo en profile.js (p. ej. "pf.book.0", "pf.levelName.diamond").
CATALOG_KEY_RE = re.compile(r"""['"](pf\.(?:book|height|dist|levelName)\.[a-zA-Z0-9_]+)['"]""")


def _extract_js_string(source: str, start: int) -> tuple[str, int]:
    """Lee un literal de cadena JS (con escapes básicos) a partir del carácter de apertura."""
    quote = source[start]
    out = []
    i = start + 1
    n = len(source)
    while i < n:
        ch = source[i]
        if ch == "\\" and i + 1 < n:
            nxt = source[i + 1]
            escapes = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
            out.append(escapes.get(nxt, nxt))
            i += 2
            continue
        if ch == quote:
            return "".join(out), i + 1
        out.append(ch)
        i += 1
    raise ValueError(f"Cadena sin cerrar en posición {start}")


def _skip_ws_and_comments(source: str, pos: int) -> int:
    n = len(source)
    while pos < n:
        ch = source[pos]
        if ch.isspace():
            pos += 1
        elif source.startswith("//", pos):
            nl = source.find("\n", pos)
            pos = n if nl == -1 else nl + 1
        elif source.startswith("/*", pos):
            end = source.find("*/", pos + 2)
            pos = n if end == -1 else end + 2
        else:
            break
    return pos


def _parse_flat_object(source: str, brace_pos: int) -> tuple[dict[str, str], int]:
    """Analiza un objeto literal JS ``{ "clave": "valor", ... }`` detectando claves duplicadas."""
    assert source[brace_pos] == "{"
    pos = brace_pos + 1
    result: dict[str, str] = {}
    n = len(source)
    while pos < n:
        pos = _skip_ws_and_comments(source, pos)
        if pos >= n:
            raise ValueError("Objeto sin cerrar en i18n.js")
        if source[pos] == "}":
            return result, pos + 1
        if source[pos] not in ('"', "'"):
            raise ValueError(f"Se esperaba clave entre comillas en posición {pos}: {source[pos:pos+30]!r}")
        key, pos = _extract_js_string(source, pos)
        pos = _skip_ws_and_comments(source, pos)
        if pos >= n or source[pos] != ":":
            raise ValueError(f"Se esperaba ':' tras clave {key!r}")
        pos = _skip_ws_and_comments(source, pos + 1)
        if pos >= n or source[pos] not in ('"', "'"):
            raise ValueError(f"Se esperaba valor de cadena para {key!r}")
        val, pos = _extract_js_string(source, pos)
        if key in result:
            raise ValueError(f"Clave duplicada en diccionario: {key!r}")
        result[key] = val
        pos = _skip_ws_and_comments(source, pos)
        if pos < n and source[pos] == ",":
            pos += 1
    raise ValueError("Fin inesperado de archivo al leer objeto de traducciones")


def parse_i18n_strings(path: Path = I18N_FILE) -> dict[str, dict[str, str]]:
    """Extrae los diccionarios ``es`` y ``en`` de ``export const STRINGS = { ... }``."""
    source = path.read_text(encoding="utf-8")
    match = re.search(r"export\s+const\s+STRINGS\s*=\s*\{", source)
    if not match:
        raise AssertionError("No se encontró `export const STRINGS = {` en web/js/i18n.js")
    pos = match.end()
    langs: dict[str, dict[str, str]] = {}
    n = len(source)
    while pos < n:
        pos = _skip_ws_and_comments(source, pos)
        if pos >= n:
            break
        if source[pos] == "}":
            break
        lang_match = re.match(r"([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*\{", source[pos:])
        if not lang_match:
            raise ValueError(f"Formato inesperado en STRINGS en posición {pos}: {source[pos:pos+40]!r}")
        lang = lang_match.group(1)
        brace_pos = pos + lang_match.end() - 1
        langs[lang], pos = _parse_flat_object(source, brace_pos)
        pos = _skip_ws_and_comments(source, pos)
        if pos < n and source[pos] == ",":
            pos += 1
    if path == I18N_FILE:
        overlay = parse_i18n_strings(ROOT / "web/obs/strings.js")
        for lang, items in overlay.items():
            if set(langs[lang]) & set(items):
                raise AssertionError("Clave duplicada entre el panel y el overlay")
            langs[lang].update(items)
    return langs


class _DataI18nParser(HTMLParser):
    ATTRS = {"data-i18n", "data-i18n-aria", "data-i18n-title", "data-i18n-placeholder"}

    def __init__(self) -> None:
        super().__init__()
        self.keys: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name in self.ATTRS and value:
                self.keys.append((name, value))


class TestI18n(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.strings = parse_i18n_strings()

    def test_languages_present(self) -> None:
        self.assertEqual(set(self.strings.keys()), {"es", "en"})
        self.assertGreater(len(self.strings["es"]), 200)

    def test_exact_key_parity_es_en(self) -> None:
        es_keys = set(self.strings["es"].keys())
        en_keys = set(self.strings["en"].keys())
        missing_in_en = sorted(es_keys - en_keys)
        missing_in_es = sorted(en_keys - es_keys)
        self.assertEqual(missing_in_en, [], f"Claves faltantes en en: {missing_in_en}")
        self.assertEqual(missing_in_es, [], f"Claves faltantes en es: {missing_in_es}")

    def test_placeholder_parity_es_en(self) -> None:
        mismatches = []
        for key in sorted(self.strings["es"].keys()):
            es_val = self.strings["es"][key]
            en_val = self.strings["en"][key]
            self.assertTrue(es_val.strip(), f"Valor vacío en es para {key!r}")
            self.assertTrue(en_val.strip(), f"Valor vacío en en para {key!r}")
            es_vars = sorted(set(PLACEHOLDER_RE.findall(es_val)))
            en_vars = sorted(set(PLACEHOLDER_RE.findall(en_val)))
            if es_vars != en_vars:
                mismatches.append((key, es_vars, en_vars))
        self.assertEqual(mismatches, [], f"Placeholders distintos entre es y en: {mismatches}")

    def test_html_data_i18n_keys_exist(self) -> None:
        parser = _DataI18nParser()
        for html_file in (HTML_FILE, ROOT / "web" / "obs" / "index.html", ROOT / "web/obs/source.html"):
            parser.feed(html_file.read_text(encoding="utf-8"))
        self.assertGreater(len(parser.keys), 50, "Se esperaban atributos data-i18n* en dashboard.html")
        es_keys = self.strings["es"]
        en_keys = self.strings["en"]
        missing = []
        for attr, key in parser.keys:
            if key not in es_keys or key not in en_keys:
                missing.append((attr, key))
        self.assertEqual(missing, [], f"Claves data-i18n* inexistentes en STRINGS: {missing}")

    def test_js_t_literals_exist(self) -> None:
        es_keys = self.strings["es"]
        en_keys = self.strings["en"]
        js_files = sorted(JS_DIR.glob("*.js")) + sorted((ROOT / "web" / "obs").glob("*.js"))
        self.assertGreaterEqual(len(js_files), 8, "Se esperaban los módulos ES en web/js/")
        found_keys: set[str] = set()
        missing = []
        for js_file in js_files:
            content = js_file.read_text(encoding="utf-8")
            for match in T_CALL_RE.finditer(content):
                key = match.group(2)
                found_keys.add(key)
                if key not in es_keys or key not in en_keys:
                    missing.append((js_file.name, key))
            for match in CATALOG_KEY_RE.finditer(content):
                key = match.group(1)
                found_keys.add(key)
                if key not in es_keys or key not in en_keys:
                    missing.append((js_file.name, key))
        self.assertGreater(len(found_keys), 150, "Se esperaban llamadas t(...) en web/js/*.js")
        self.assertEqual(missing, [], f"Claves t(...) inexistentes en STRINGS: {missing}")


if __name__ == "__main__":
    unittest.main()
