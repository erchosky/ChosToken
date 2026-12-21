"""Comprueba que los módulos ES del panel solo importan nombres que existen.

Un `import { x } from "./y.js"` con un nombre que `y.js` no exporta hace fallar el módulo entero
al cargarlo en el navegador (p. ej. Mi perfil quedaba en «No se pudo leer el detalle»), y ninguna
otra prueba offline lo ve. Análisis estático sin dependencias: basta con expresiones regulares
sobre el código sin comentarios.
"""

from pathlib import Path
import re
import unittest

HERE = Path(__file__).resolve().parent
WEB_DIRS = [HERE / "web" / "js", HERE / "web" / "obs"]

COMMENTS_RE = re.compile(r"/\*.*?\*/|(?<![:\"'`\\])//[^\n]*", re.S)
DECL_EXPORT_RE = re.compile(r"export\s+(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)")
LIST_EXPORT_RE = re.compile(r"export\s*\{([^}]*)\}")
DEFAULT_EXPORT_RE = re.compile(r"export\s+default\b")
STATIC_IMPORT_RE = re.compile(r"import\s+([\w$\s,{}*]*?)\s+from\s+[\"']([^\"']+)[\"']")
DYNAMIC_IMPORT_RE = re.compile(r"import\(\s*[\"']([^\"']+)[\"']\s*\)")


def _source(path: Path) -> str:
    return COMMENTS_RE.sub(" ", path.read_text(encoding="utf-8"))


def _exports(path: Path) -> set:
    text = _source(path)
    names = set(DECL_EXPORT_RE.findall(text))
    for group in LIST_EXPORT_RE.findall(text):
        for part in group.split(","):
            pieces = part.split(" as ")
            name = pieces[-1].strip()
            if name:
                names.add(name)
    if DEFAULT_EXPORT_RE.search(text):
        names.add("default")
    return names


class JsImports(unittest.TestCase):
    def test_los_nombres_importados_existen(self):
        problems, cache = [], {}
        files = [path for folder in WEB_DIRS if folder.is_dir() for path in sorted(folder.glob("*.js"))]
        self.assertTrue(files)
        for path in files:
            text = _source(path)
            for clause, spec in STATIC_IMPORT_RE.findall(text):
                if not spec.startswith("."):
                    continue
                target = (path.parent / spec).resolve()
                if not target.is_file():
                    problems.append(f"{path.name}: no existe {spec}")
                    continue
                brace = re.search(r"\{([^}]*)\}", clause)
                if not brace:
                    continue
                exported = cache.setdefault(target, _exports(target))
                for part in brace.group(1).split(","):
                    name = part.split(" as ")[0].strip()
                    if name and name not in exported:
                        problems.append(f"{path.name}: «{name}» no lo exporta {spec}")
            for spec in DYNAMIC_IMPORT_RE.findall(text):
                if spec.startswith(".") and not (path.parent / spec).resolve().is_file():
                    problems.append(f"{path.name}: import() de un módulo inexistente {spec}")
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
