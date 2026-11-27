"""Genera solo web_ui.py; conserva la estructura modular del programa."""
from pathlib import Path


WEB_ROOT = Path(__file__).resolve().parent
WEB_ASSETS = (
    ("/* ESTILOS_CSS */", "estilos.css"),
    ("/* REGISTRO_INDEXEDDB */", "registro.js"),
    ("/* CONTROL_JS */", "control.js"),
)


def generate_web():
    html = (WEB_ROOT / "web" / "index.html").read_text(encoding="utf-8")
    for marker, filename in WEB_ASSETS:
        if html.count(marker) != 1:
            raise ValueError("Se esperaba un marcador unico: " + marker)
        html = html.replace(marker, (WEB_ROOT / "web" / filename).read_text(encoding="utf-8"))
    target = WEB_ROOT / "web_ui.py"
    target.write_text(
        '# Generado desde web/ por generar_horno_web.py; no editar manualmente.\n'
        + 'PAGE = ' + repr(html) + '\n',
        encoding="utf-8", newline="\n")
    print("Interfaz generada:", target)
    print("HTML:", len(html.encode("utf-8")), "bytes. main.py conserva su arranque modular.")


if __name__ == "__main__":
    generate_web()
