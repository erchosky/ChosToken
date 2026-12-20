"""Comprueba que la etiqueta de la release es v<VERSION>-<commit> del commit que se va a compilar.

El actualizador de la app compara esa etiqueta con build-info.json: si no coincidieran, las apps
instaladas no reconocerían la versión nueva o se actualizarían en bucle.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(tag: str) -> int:
    version = re.search(r'^VERSION = "([^"]+)"', (ROOT / "ai_usage.py").read_text(encoding="utf-8"), re.M).group(1)
    match = re.fullmatch(r"v(\d{1,4}(?:\.\d{1,4}){0,3})-([0-9a-f]{7,40})", tag)
    if not match:
        print(f"La etiqueta «{tag}» no tiene la forma v<versión>-<commit> (por ejemplo v{version}-abc1234).")
        return 1
    head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    if match[1] != version:
        print(f"La etiqueta es de la versión {match[1]}, pero VERSION en ai_usage.py es {version}.")
        return 1
    if not head.startswith(match[2]):
        print(f"La etiqueta apunta al commit {match[2]}, pero se está compilando {head[:12]}.")
        return 1
    print(f"Etiqueta correcta: versión {version}, commit {head[:12]}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
