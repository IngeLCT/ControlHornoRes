"""Genera UI y un archivo autonomo F5 a partir de las fuentes del horno Web."""
import ast
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parent
WEB_SOURCES = ("burst_fire.py", "config_horno.py", "config_web.py", "pt100.py",
               "http_pico.py", "sensorwatts.py", "web_ui.py", "web_horno.py",
               "main_horno_web.py")
WEB_LOCAL_MODULES = {Path(name).stem for name in WEB_SOURCES}


def generate_web():
    html = (WEB_ROOT / "web" / "index.html").read_text(encoding="utf-8")
    html = html.replace("/* REGISTRO_INDEXEDDB */", (WEB_ROOT / "web" / "registro.js").read_text(encoding="utf-8"))
    (WEB_ROOT / "web_ui.py").write_text(
        '# Generado desde web/index.html; no editar manualmente.\nPAGE = ' + repr(html) + '\n',
        encoding="utf-8", newline="\n")
    parts = ["# GENERADO por generar_horno_web.py. Inicio en STOP. GP10 sin cambios.\n"]
    for filename in WEB_SOURCES:
        source = (WEB_ROOT / filename).read_text(encoding="utf-8-sig")
        lines = source.splitlines(keepends=True)
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module in WEB_LOCAL_MODULES:
                for index in range(node.lineno - 1, node.end_lineno):
                    lines[index] = "\n"
        parts.append("\n# Fuente: " + filename + "\n" + "".join(lines) + "\n")
    content = "".join(parts)
    compile(content, "horno_web_autonomo.py", "exec")
    target = WEB_ROOT / "horno_web_autonomo.py"
    target.write_text(content, encoding="utf-8", newline="\n")
    (WEB_ROOT / "main.py").write_text(content, encoding="utf-8", newline="\n")
    print("Generado:", target)
    print("HTML:", len(html.encode("utf-8")), "bytes. Programa autonomo:", target.stat().st_size, "bytes.")


if __name__ == "__main__":
    generate_web()
