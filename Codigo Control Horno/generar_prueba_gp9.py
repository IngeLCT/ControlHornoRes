"""Genera una prueba para F5/Thonny sin copiar modulos al almacenamiento Pico.

La version autonoma concatena las fuentes actuales y elimina unicamente sus
imports locales; el algoritmo se mantiene en burst_fire.py.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES = ("burst_fire.py", "config_horno.py", "consola_burst.py",
           "preparar_prueba_gp9.py")
LOCAL_MODULES = {"burst_fire", "config_horno", "consola_burst"}


def generate():
    parts = ["# GENERADO por generar_prueba_gp9.py. Editar las fuentes originales.\n"
             "# Ejecutar con F5 en Thonny. Inicio en STOP; autoprueba con 0 ciclos.\n"]
    for name in SOURCES:
        source = (ROOT / name).read_text(encoding="utf-8-sig")
        lines = source.splitlines(keepends=True)
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module in LOCAL_MODULES:
                for index in range(node.lineno - 1, node.end_lineno):
                    lines[index] = "\n"
        parts.append("\n# Fuente: " + name + "\n" + "".join(lines) + "\n")
    result = "".join(parts)
    compile(result, "prueba_gp9_autonoma.py", "exec")
    target = ROOT / "prueba_gp9_autonoma.py"
    target.write_text(result, encoding="utf-8", newline="\n")
    print("Generado:", target)


if __name__ == "__main__":
    generate()
