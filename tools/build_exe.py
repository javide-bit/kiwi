"""
build_exe.py - Compila KIWI en ejecutables portables y autocontenidos:

    deploy/v<versión>/KIWI.exe      interfaz gráfica
    deploy/v<versión>/KIWI-cli.exe  línea de comandos

Cada .exe es un único archivo con Python, Tk, PyMuPDF, Pillow, tkinterdnd2, ttkbootstrap,
los logos y un Tesseract OCR mínimo con idioma español (vendor/tessdata). No necesita nada
instalado en el equipo destino. La única función que usa la red es la descarga de páginas
por URL del conversor web, y solo cuando el usuario pega una URL.

Requisito para compilar: Tesseract instalado en esta máquina (se copian su .exe y DLLs).
"""

import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
WORK = os.path.join(ROOT, "tools", ".build")  # temporales (fuera de git)
TESSERACT_SRC = r"C:\Program Files\Tesseract-OCR"


def app_version() -> str:
    with open(os.path.join(SRC, "kiwi_app.py"), encoding="utf-8") as f:
        return re.search(r'^APP_VERSION = "([^"]+)"', f.read(), re.M).group(1)


def dlls_necesarias(exe: str) -> set:
    """DLLs de la carpeta de Tesseract de las que depende el exe (cierre transitivo).
    Evita copiar los 160 MB de la instalación (herramientas de entrenamiento, ICU, pango...)."""
    import pefile
    base = os.path.dirname(exe)
    locales = {f.lower(): f for f in os.listdir(base) if f.lower().endswith(".dll")}
    necesarias, pendientes = set(), [exe]
    while pendientes:
        pe = pefile.PE(pendientes.pop(), fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        for imp in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            nombre = imp.dll.decode().lower()
            if nombre in locales and locales[nombre] not in necesarias:
                necesarias.add(locales[nombre])
                pendientes.append(os.path.join(base, locales[nombre]))
    return necesarias


def preparar_tesseract() -> str:
    """Monta en tools/.build/tesseract: tesseract.exe + DLLs + tessdata del proyecto (solo español)."""
    exe = os.path.join(TESSERACT_SRC, "tesseract.exe")
    if not os.path.isfile(exe):
        sys.exit(f"[!] No se encuentra {exe}. Instala Tesseract en esta máquina para compilar.")
    destino = os.path.join(WORK, "tesseract")
    shutil.rmtree(destino, ignore_errors=True)
    os.makedirs(destino)
    shutil.copy2(exe, destino)
    for dll in dlls_necesarias(exe):
        shutil.copy2(os.path.join(TESSERACT_SRC, dll), destino)
    shutil.copytree(os.path.join(ROOT, "vendor", "tessdata"), os.path.join(destino, "tessdata"))
    return destino


def compilar(nombre: str, ventana: bool, version: str, tesseract_dir: str) -> None:
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile",
        "--windowed" if ventana else "--console",
        f"--name={nombre}",
        f"--icon={os.path.join(SRC, 'assets', 'kiwi_logo.ico')}",
        f"--add-data={os.path.join(SRC, 'assets')};assets",
        f"--add-data={tesseract_dir};tesseract",
        "--collect-all=tkinterdnd2",
        "--collect-all=ttkbootstrap",
        # pymupdf importa pymupdf.layout si está instalado; KIWI no lo usa y en el
        # .exe faltan sus modelos ONNX (FileNotFoundError al arrancar). Fuera: ~40 MB menos.
        "--exclude-module=pymupdf.layout",
        "--exclude-module=onnxruntime",
        f"--paths={SRC}",
        f"--distpath={os.path.join(ROOT, 'deploy', f'v{version}')}",
        f"--workpath={WORK}",
        f"--specpath={WORK}",
        os.path.join(SRC, "kiwi_app.py"),
    ]
    print(f"\n[*] Compilando {nombre}.exe ...")
    if subprocess.run(cmd, cwd=ROOT).returncode != 0:
        sys.exit(f"[!] Falló la compilación de {nombre}.exe")


def main():
    version = app_version()
    tesseract_dir = preparar_tesseract()
    compilar("KIWI", True, version, tesseract_dir)
    compilar("KIWI-cli", False, version, tesseract_dir)
    print(f"\n[OK] Ejecutables portables en {os.path.join(ROOT, 'deploy', f'v{version}')}")


if __name__ == "__main__":
    main()
