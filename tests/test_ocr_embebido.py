# -*- coding: utf-8 -*-
"""
Regresiones del OCR en el .exe autocontenido:
- con Tesseract embebido (sys._MEIPASS) no se usa un ocrmypdf externo;
- pedir modo 'ocrmypdf' sin ocrmypdf acaba con OCR de Tesseract (vía el reintento)
  en vez de dejar el PDF sin texto, que es lo que ocurre en el .exe.
"""

import os
import sys
import tempfile

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from pdfmd import extract, utils
from pdfmd.models import Options


def test_embebido_ignora_ocrmypdf_externo():
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "tesseract", "tessdata"))
        open(os.path.join(tmp, "tesseract", "tesseract.exe"), "wb").close()
        sys._MEIPASS = tmp
        try:
            assert utils.find_ocrmypdf_binary() is None
            assert utils.find_tesseract_binary() == os.path.join(tmp, "tesseract", "tesseract.exe")
            assert utils.buscar_mejor_tessdata() == os.path.join(tmp, "tesseract", "tessdata")
        finally:
            del sys._MEIPASS
    print("  [OK] Tesseract embebido: sin ocrmypdf externo y tessdata propio")


def _pdf_escaneado(ruta):
    img = Image.new("RGB", (1700, 2200), "white")
    d = ImageDraw.Draw(img)
    fuente = ImageFont.truetype("arial.ttf", 48)
    lineas = ["Denuncia presentada por la vecina del portal.",
              "Manifiesta que vio a dos personas junto al coche",
              "poco antes del incendio y que salieron corriendo",
              "por la misma calle en dirección a la plaza."]
    for i, linea in enumerate(lineas):
        d.text((120, 200 + i * 80), linea, fill="black", font=fuente)
    png = ruta + ".png"
    img.save(png)
    doc = pymupdf.open()
    pagina = doc.new_page(width=612, height=792)
    pagina.insert_image(pagina.rect, filename=png)
    doc.save(ruta)


def test_modo_ocrmypdf_sin_ocrmypdf_usa_tesseract():
    if not utils.is_tesseract_available():
        print("  [SKIP] Tesseract no instalado")
        return
    original = extract.is_ocrmypdf_available
    extract.is_ocrmypdf_available = lambda: False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            pdf = os.path.join(tmp, "escaneado.pdf")
            _pdf_escaneado(pdf)
            pages, meta = extract.extract_pages(pdf, Options(ocr_mode="ocrmypdf", ocr_lang="spa+eng"))
            texto = " ".join(s.text for p in pages for b in p.blocks for l in b.lines for s in l.spans)
            assert "vecina" in texto, texto
            assert meta.capa_texto == "ocr", meta.capa_texto
    finally:
        extract.is_ocrmypdf_available = original
    print("  [OK] modo ocrmypdf sin ocrmypdf -> OCR con Tesseract")


def test_reintento_ocr_no_entra_en_bucle():
    """Tras 'Repetir con OCR', si sigue sin texto se avisa una vez y no se vuelve a preguntar."""
    import kiwi_app
    root = kiwi_app.tk.Tk()
    root.withdraw()
    originales = (kiwi_app.messagebox.askyesno, kiwi_app.messagebox.showwarning, kiwi_app.messagebox.showinfo)
    llamadas = []
    try:
        app = kiwi_app.KiwiAppGUI(root)
        kiwi_app.messagebox.askyesno = lambda *a, **k: (llamadas.append("PREGUNTA"), True)[1]
        kiwi_app.messagebox.showwarning = lambda *a, **k: llamadas.append("AVISO")
        kiwi_app.messagebox.showinfo = lambda *a, **k: llamadas.append("INFO")
        app._repetir_con_ocr = lambda items, out: setattr(app, "_reintento_ocr_en_curso", True)
        stats = {"converted": 1, "total": 1, "capas": {"ausente": 1},
                 "sin_texto": [("a.pdf", "a.md")], "output_dir": "."}
        app._on_converter_finished(dict(stats))  # conversión: pregunta y reintenta
        app._on_converter_finished(dict(stats))  # fin del reintento: aviso, sin pregunta
        assert llamadas == ["PREGUNTA", "AVISO"], llamadas
    finally:
        kiwi_app.messagebox.askyesno, kiwi_app.messagebox.showwarning, kiwi_app.messagebox.showinfo = originales
        root.destroy()
    print("  [OK] 'Repetir con OCR' no entra en bucle")


def run_all():
    test_embebido_ignora_ocrmypdf_externo()
    test_modo_ocrmypdf_sin_ocrmypdf_usa_tesseract()
    test_reintento_ocr_no_entra_en_bucle()
    print("[OK] PRUEBAS DE OCR EMBEBIDO PASARON")


if __name__ == "__main__":
    run_all()
