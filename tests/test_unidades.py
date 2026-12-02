# -*- coding: utf-8 -*-
"""
Pruebas unitarias de las heurísticas de pdfmd y de las utilidades de KIWI.

Complementan a test_pdfmd.py (pipeline completo sobre un PDF sintético) y a
test_kiwi.py (motor de recolección), cubriendo los casos concretos que
motivaron cada corrección.
"""

import os
import shutil
import tempfile

import pymupdf as fitz
from PIL import Image

from pdfmd import Options, pdf_to_markdown
from pdfmd.equations import convert_line_text
from pdfmd.models import Block, DocumentMetadata, Line, PageText, Span
from pdfmd.render import render_document, yaml_quote
from pdfmd.tables import detect_spaced_table_lines
from pdfmd.transform import _defragment, is_page_number_line, normalize_bullet, transform_pages
from pdfmd.web_print import limpiar_impresion_web

from kiwi_app import KiwiConverterRunner, ruta_visible


def _linea(texto):
    return Line(spans=[Span(text=texto)])


def cuerpo(md: str) -> str:
    """Devuelve el Markdown sin el frontmatter, que ahora audita lo suprimido."""
    if md.startswith("---"):
        partes = md.split("---", 2)
        if len(partes) == 3:
            return partes[2]
    return md


def test_ecuaciones():
    # Fórmula pura -> bloque display
    assert convert_line_text("E = mc²") == "$$E = mc^{2}$$"
    # Etiqueta + fórmula -> la prosa queda fuera del modo matemático
    assert convert_line_text("Ecuacion: α + β = γ") == r"Ecuacion: $\alpha + \beta = \gamma$"
    # Prosa con símbolo duro -> solo el símbolo se envuelve
    assert convert_line_text("El coeficiente α mide la dispersion") == \
        r"El coeficiente $\alpha$ mide la dispersion"
    # Los símbolos legibles en texto plano no se tocan dentro de prosa
    assert convert_line_text("La temperatura sube 25° cada hora") == \
        "La temperatura sube 25° cada hora"
    # Una línea ya en LaTeX no se vuelve a envolver
    assert convert_line_text("$x^{2}$") == "$x^{2}$"
    print("  -> PASSED: conversión de ecuaciones")


def test_numeros_de_pagina():
    for txt in ("12", "- 7 -", "Página 3 de 40", "Page 3/40", "| 5 |"):
        assert is_page_number_line(txt), f"Debería detectarse como paginación: {txt}"
    for txt in ("2024 fue un año clave", "Capitulo 3", "3.1 Metodologia"):
        assert not is_page_number_line(txt), f"No es paginación: {txt}"
    print("  -> PASSED: detección de numeración de página")


def test_defragmentacion_respeta_tablas():
    """La fusión de líneas huérfanas no debe destruir las columnas de una tabla."""
    filas = [_linea("Metrica       Valor       Estado"),
             _linea("Precision     98.5%       Aprobado"),
             _linea("Latencia      12ms        Optimo")]
    fusionadas = _defragment(filas, Options())
    assert len(fusionadas) == 3, f"Las filas no deben fusionarse, quedaron {len(fusionadas)}"

    # En cambio, una línea corta de prosa sí se une con la siguiente
    prosa = [_linea("Texto corto"), _linea("que continua en la linea siguiente.")]
    assert len(_defragment(prosa, Options())) == 1
    print("  -> PASSED: defragmentación respeta tablas")


def test_tabla_espaciada_rechaza_prosa():
    prosa = [_linea("Este parrafo tiene  un doble espacio accidental y es muy largo de verdad"),
             _linea("Y esta segunda linea  tambien lo tiene, pero sigue siendo prosa corriente")]
    assert detect_spaced_table_lines(prosa) is None
    print("  -> PASSED: la detección de tablas rechaza prosa")


def test_normalizacion_de_vinetas():
    linea = _linea("• Primer elemento de la lista")
    normalize_bullet(linea)
    assert linea.text() == "- Primer elemento de la lista", linea.text()
    linea = Line(spans=[Span(text="-"), Span(text="-Que consta", bold=True)])
    normalize_bullet(linea)
    assert linea.text() == "- Que consta", linea.text()
    assert linea.spans[-1].bold
    print("  -> PASSED: normalización de viñetas")


def test_cabecera_fuera_del_orden_de_extraccion():
    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, "formulario.pdf")
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 175), "Se extiende la presente diligencia")
            page.insert_text((72, 192), "-- Se incorpora el escrito.")
            page.insert_text((72, 208), "--Que consta en el expediente.")
            # El generador escribe la cabecera al final aunque se vea arriba.
            page.insert_text((72, 122), "Instructor: 631578")
            doc.save(pdf)

        md = pdf_to_markdown(pdf, os.path.join(tmp, "formulario.md"), Options(ocr_mode="off"))
        assert "Instructor: 631578\n\nSe extiende la presente diligencia" in md
        assert "- Se incorpora el escrito.\n- Que consta en el expediente." in md


def test_titular_partido_con_firma_y_entradilla():
    def line(text, size, y, **style):
        return Line([Span(text, size=size, **style)], (64, y, 510, y + size))

    header = Block(lines=[line("DIARIO · CULTURA · 27/11/2026 · ALBA RUIZ", 8, 65),
                          line("Abre el nuevo centro", 19, 86, bold=True),
                          line("cultural del barrio", 19, 108, bold=True)], bbox=(64, 65, 510, 127))
    lead = Block(lines=[line("La apertura se celebrará el martes", 11, 139, italic=True),
                        line("con actividades para todas las edades", 11, 154, italic=True)],
                 bbox=(64, 139, 510, 165))
    url = Block(lines=[line("https://ejemplo.org/cultura", 8, 178)], bbox=(64, 178, 510, 186))
    text = "El programa propone talleres y visitas para los vecinos durante los próximos meses. " * 3
    body = Block(lines=[line(text, 11, 218)], bbox=(64, 218, 510, 229))
    options = Options(include_frontmatter=False)
    pages = transform_pages([PageText(blocks=[header, lead, url, body])], options)
    md = render_document(pages, output_md_path="articulo.md", options=options)
    assert "### DIARIO" not in md, "El cintillo pequeño no debe promoverse a encabezado"
    assert "DIARIO · CULTURA · 27/11/2026 · ALBA RUIZ\n\n# Abre el nuevo centro cultural del barrio\n\n" in md
    assert "*La apertura se celebrará el martes con actividades para todas las edades*\n\nhttps://" in md
    print("  -> PASSED: titular partido con cintillo y entradilla")


def test_flags_fuente_pymupdf():
    """Flags de PyMuPDF: 1=superíndice, 2=cursiva, 8=monoespaciado, 16=negrita."""
    page_dict = {
        "width": 595.0,
        "height": 842.0,
        "blocks": [{
            "type": 0,
            "bbox": (50, 50, 400, 70),
            "lines": [{
                "bbox": (50, 50, 400, 70),
                "spans": [
                    {"text": "cursiva", "size": 11.0, "flags": 6, "font": "Times-Italic", "bbox": (50, 50, 100, 62)},
                    {"text": "negrita", "size": 11.0, "flags": 16, "font": "LiberationSans", "bbox": (105, 50, 160, 62)},
                    {"text": "volado", "size": 7.0, "flags": 1, "font": "Times-Roman", "bbox": (165, 50, 180, 62)},
                    {"text": "codigo", "size": 10.0, "flags": 8, "font": "CustomFont", "bbox": (185, 50, 230, 62)},
                ],
            }],
        }],
    }
    pt = PageText.from_pymupdf_dict(page_dict, page_num=1)
    spans = pt.blocks[0].lines[0].spans
    assert spans[0].italic and not spans[0].bold, "flags=6 (serif+italic) no es negrita"
    assert spans[1].bold and not spans[1].italic, "flags=16 es negrita"
    assert not spans[2].italic and not spans[2].bold, "flags=1 (superíndice) no es cursiva"
    assert spans[3].monospace, "flags=8 es monoespaciado"
    print("  -> PASSED: interpretación correcta de flags de fuente PyMuPDF")


def test_vinetas_doble_guion_y_listas_partidas():
    """'-- CONSTE Y CERTIFICO.' no es título y una viñeta partida continúa en el mismo ítem."""
    def blk(text, y, size=9.0, x1=545.0):
        line = Line([Span(text, size=size)], (90.0, y, x1, y + size))
        return Block(lines=[line], bbox=(90.0, y, x1, y + size))

    blocks = [
        blk("-- Se adjunta al presente documento el acta correspondiente.", 348.2, x1=520.2),
        blk("-- Los datos personales serán tratados conforme a la normativa de", 363.2),
        blk("protección de datos para fines de prevención e investigación.", 378.2, x1=390.0),
        blk("-- CONSTE Y CERTIFICO.", 420.0, size=10.0, x1=185.0),
        blk("Cuerpo base normal en 12pt para fijar el tamaño predominante del documento. " * 4, 460.0, size=12.0),
    ]
    options = Options(include_frontmatter=False)
    pages = transform_pages([PageText(blocks=blocks)], options)
    md = render_document(pages, output_md_path="acta.md", options=options)
    assert "### -- CONSTE Y CERTIFICO." not in md
    assert "- CONSTE Y CERTIFICO." in md
    assert "normativa de protección de datos" in md
    print("  -> PASSED: doble guion en mayúsculas y continuación de ítems de lista")


def test_subtitulo_negrita_no_se_funde_con_parrafo():
    """Un subtítulo aislado en negrita no se pega al párrafo normal siguiente."""
    sub = Block(lines=[Line([Span("Apoyo a Palestina", size=12.0, bold=True)], (43.5, 627.4, 146.9, 640.8))],
                bbox=(43.5, 627.4, 146.9, 640.8))
    body = Block(lines=[Line([Span("Israel y Marruecos mantienen un acuerdo de cooperación.", size=12.0)],
                             (43.5, 647.1, 552.8, 660.5))],
                 bbox=(43.5, 647.1, 552.8, 660.5))
    options = Options(include_frontmatter=False)
    pages = transform_pages([PageText(blocks=[sub, body])], options)
    md = render_document(pages, output_md_path="sub.md", options=options)
    assert "**Apoyo a Palestina**\n\nIsrael y Marruecos" in md
    print("  -> PASSED: subtítulo en negrita separado del párrafo siguiente")


def test_impresion_web_ocrmypdf_lineas_separadas():
    """limpiar_impresion_web funciona también cuando OCRmyPDF separa cabecera/pie y bloques por línea."""
    title = "El nuevo centro cultural abre sus puertas en el barrio"
    url = "https://ejemplo.org/noticias/centro-cultural"

    def line(text, x0, y0, x1, size=6.0):
        return Line([Span(text, size=size)], (x0, y0, x1, y0 + size))

    def one(text, x0=50.0, y0=120.0, x1=545.0, size=6.0):
        l = line(text, x0, y0, x1, size=size)
        return Block(lines=[l], bbox=l.bbox)

    def header_blk():
        l1 = line("29/11/26, 9:09", 24.5, 16.2, 75.0, 6.6)
        l2 = line(title, 180.0, 16.2, 480.0, 6.6)
        return Block(lines=[l1, l2], bbox=(24.5, 16.2, 480.0, 24.2))

    def footer_blk(n):
        l1 = line(url, 24.7, 820.8, 316.0, 6.6)
        l2 = line(f"{n}/3", 560.0, 820.8, 574.2, 6.6)
        return Block(lines=[l1, l2], bbox=(24.7, 820.8, 574.2, 828.9))

    p1_line = "El centro abrirá por la tarde y contará con un salón amplio para encuentros vecinales del distrito."
    p2_line = "La segunda parte del programa incluye talleres abiertos al público durante todo el otoño en el barrio."
    thumb = Block(block_type="image", image_bytes=b"fake", bbox=(90.0, 725.0, 143.0, 761.0), page_num=1)

    pages = [
        PageText(page_num=1, ocr_aplicado=True, blocks=[
            header_blk(),
            one("«MacRBookAi", x0=432.0, y0=143.0, x1=573.0, size=19.5),
            one("-5:16 a)", x0=520.0, y0=526.0, x1=548.0, size=5.6),
            one(p1_line, x0=50.0, y0=546.0, x1=546.0),
            one("THE OBJECTIVE.", x0=50.0, y0=560.0, x1=101.0),
            thumb,
            one("Otra noticia sobre el barrio en páginas de cultura", x0=146.0, y0=726.0, x1=386.0),
            one("Antonio Rodríguez", x0=146.0, y0=736.0, x1=179.0, size=3.3),
            one("Lidia Ramírez", x0=146.0, y0=743.0, x1=170.0, size=3.2),
            one(p2_line, x0=50.0, y0=776.7, x1=546.0),
            footer_blk(1),
        ]),
        PageText(page_num=2, ocr_aplicado=True, blocks=[
            header_blk(),
            one(p2_line, x0=50.0, y0=30.0, x1=546.0),
            one("Antonio Rodríguez (Madrid, 1976). Estudió Periodismo. Ver mas", x0=55.0, y0=478.0, x1=547.0),
            one("ar@ejemplo.org", x0=82.0, y0=507.0, x1=129.0),
            Block(lines=[
                line("( CULTURA ) ( VECINOS )", 50.0, 523.0, 260.0),
                line("f", 265.0, 523.0, 270.0),
                line("BARRIO () DISTRITO (SUR) )", 275.0, 523.0, 540.0),
                line("ea", 542.0, 523.0, 550.0),
            ], bbox=(50.0, 523.0, 550.0, 533.0)),
            one("¿Te ha gustado este artículo? ¡Apóyanos aquí!", x0=236.0, y0=543.9, x1=362.0),
            one("Patrocinado por Tienda Azul", x0=51.0, y0=745.0, x1=307.0),
            footer_blk(2),
        ]),
        PageText(page_num=3, ocr_aplicado=True, blocks=[
            header_blk(),
            one("Patrocinado por Vuelos Rápidos", x0=51.0, y0=200.0, x1=300.0),
            footer_blk(3),
        ]),
    ]
    metadata = DocumentMetadata(title=title)
    assert limpiar_impresion_web(pages, metadata)
    assert metadata.url_origen == url
    text = "\n".join(b.text() for p in pages for b in p.blocks if b.lines)
    assert title in text and p1_line in text and p2_line in text
    for ruido in ("MacRBookAi", "-5:16", "Otra noticia", "Lidia Ramírez", "Ver mas", "ar@ejemplo", "Patrocinado"):
        assert ruido not in text, f"Ruido no eliminado: {ruido}"
    assert not any(b.block_type == "image" for b in pages[0].blocks), "La miniatura de tarjeta relacionada debe suprimirse"
    assert not pages[2].blocks
    print("  -> PASSED: limpieza de impresión web con bloques separados de OCRmyPDF")


def test_impresion_web_separa_articulo_de_anuncios():
    title = "El nuevo centro cultural abre sus puertas en el barrio"
    url = "https://ejemplo.org/noticias/centro-cultural"

    def block(*texts, x=50, y=120, size=7):
        lines = [Line([Span(text, size=size)], (x, y + 10*i, 550, y + 10*i + size))
                 for i, text in enumerate(texts)]
        return Block(lines=lines, bbox=(x, y, 550, lines[-1].bbox[3]))

    def page(n, *body):
        return PageText(page_num=n, ocr_aplicado=True, blocks=[
            block(f"12/09/26, 9:00 {title}", y=16), *body,
            block(f"{url} {n}/3", y=821),
        ])

    paragraph = "El centro abrirá por la tarde y contará con un salón para encuentros, " * 4
    finale = "La presentación acabó tras las preguntas de los vecinos. " * 5
    pages = [
        page(1, block("Oferta de vídeo", x=445, y=145, size=15),
             block("516 wh)", x=520, y=470),
             block(paragraph, "con la colaboración del distrito.", y=500),
             block("Otra noticia sobre el barrio en páginas de cultura", x=145, y=530),
             block("Lucía Rojas", x=146, y=540),
             block(paragraph, "El acto se anunció ayer.", y=580)),
        page(2, block(finale, "La sesión se cerró a las nueve.", y=30),
             block("Biografía del autor. Ver más", y=460),
             block("autor@diarioejemplo", y=475),
             block("(CULTURA) (VECINOS) (BARRIO)", y=495),
             block("¿Te ha gustado este artículo?", y=520),
             block("Patrocinado por Tienda Azul", y=580)),
        page(3, block("Patrocinado por Vuelos Rápidos", y=200)),
    ]
    assert not limpiar_impresion_web(pages, DocumentMetadata(title="Informe de otro documento"))
    metadata = DocumentMetadata(title=title)
    assert limpiar_impresion_web(pages, metadata)
    text = "\n".join(b.text() for p in pages for b in p.blocks)
    assert title in text and paragraph in text and finale in text
    assert "Patrocinado" not in text and "Oferta de vídeo" not in text
    assert "Otra noticia" not in text and "Lucía Rojas" not in text
    assert all(term not in text for term in ("516 wh)", "Biografía", "autor@", "(CULTURA)"))
    assert not pages[2].blocks
    assert "Patrocinado por Tienda Azul" in metadata.lineas_suprimidas


def test_yaml_escapado():
    assert yaml_quote('Informe "final" del año') == '"Informe \\"final\\" del año"'
    assert yaml_quote("Titulo\ncon salto") == '"Titulo con salto"'
    print("  -> PASSED: escapado YAML del frontmatter")


def test_ruta_visible():
    assert ruta_visible("\\\\?\\C:\\datos\\a.pdf") == "C:\\datos\\a.pdf"
    assert ruta_visible("\\\\?\\UNC\\servidor\\share\\a.pdf") == "\\\\servidor\\share\\a.pdf"
    assert ruta_visible("C:\\datos\\a.pdf") == "C:\\datos\\a.pdf"
    print("  -> PASSED: normalización de rutas largas")


def test_nombres_de_salida_unicos():
    """Dos PDFs homónimos en subcarpetas distintas no deben pisarse al convertir."""
    runner = KiwiConverterRunner(items=[], output_dir="/salida")
    usados = set()
    a = runner._ruta_salida_unica(os.path.join("carpeta_a", "informe.pdf"), usados)
    b = runner._ruta_salida_unica(os.path.join("carpeta_b", "informe.pdf"), usados)
    assert a != b, "Los dos informes homónimos comparten fichero de salida"
    assert os.path.basename(b) == "informe_2.md", os.path.basename(b)
    print("  -> PASSED: nombres de salida únicos en lote")


def test_deduplicacion_de_imagenes():
    """Un mismo logotipo repetido en varias páginas se guarda una sola vez."""
    temp_dir = tempfile.mkdtemp(prefix="pdfmd_img_")
    try:
        img_path = os.path.join(temp_dir, "logo.png")
        Image.new("RGB", (120, 120), color=(74, 133, 5)).save(img_path)

        pdf_path = os.path.join(temp_dir, "repetida.pdf")
        doc = fitz.open()
        for _ in range(3):
            page = doc.new_page()
            page.insert_text((50, 50), "Pagina con logotipo corporativo repetido.", fontsize=11)
            page.insert_image(fitz.Rect(50, 80, 170, 200), filename=img_path)
        doc.save(pdf_path)
        doc.close()

        out_md = os.path.join(temp_dir, "repetida.md")
        md = pdf_to_markdown(pdf_path, out_md, options=Options(export_images=True))

        assets = os.listdir(os.path.join(temp_dir, "repetida_assets"))
        assert len(assets) == 1, f"El logotipo debe guardarse una sola vez, hay {assets}"
        assert md.count("![Imagen") == 3, "Las tres apariciones deben seguir enlazadas"
        print("  -> PASSED: deduplicación de imágenes repetidas")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_limpieza_de_cabeceras_y_pies():
    """Un informe con cabecera, pie y paginación debe salir limpio de ruido."""
    temp_dir = tempfile.mkdtemp(prefix="pdfmd_hf_")
    try:
        pdf_path = os.path.join(temp_dir, "informe.pdf")
        doc = fitz.open()
        for i in range(1, 5):
            page = doc.new_page(width=595, height=842)
            page.insert_text((50, 30), "INFORME ANUAL - CONFIDENCIAL", fontsize=8)
            page.insert_text((50, 120), f"Seccion {i}", fontsize=16)
            page.insert_text((50, 150), "Contenido del apartado con texto corriente.", fontsize=11)
            page.insert_text((50, 170), "• Primer punto de la lista", fontsize=11)
            page.insert_text((50, 190), "• Segundo punto de la lista", fontsize=11)
            page.insert_text((290, 810), str(i), fontsize=9)
            page.insert_text((50, 810), "Empresa S.A.", fontsize=8)
        doc.save(pdf_path)
        doc.close()

        md = pdf_to_markdown(pdf_path, os.path.join(temp_dir, "informe.md"), options=Options())

        # Por defecto, la cabecera desaparece del cuerpo y NO ensucia el frontmatter
        assert "CONFIDENCIAL" not in cuerpo(md), "La cabecera recurrente debe suprimirse"
        assert "Empresa S.A." not in cuerpo(md), "El pie recurrente debe suprimirse"
        assert "lineas_suprimidas:" not in md, "Por defecto no debe incluir lineas_suprimidas en el Markdown para evitar ruido"
        assert not any(l.strip() in ("1", "2", "3", "4") for l in cuerpo(md).splitlines()), \
            "La numeración de página debe suprimirse"
        assert md.count("## Seccion") == 4, "Deben conservarse los cuatro títulos"
        assert md.count("- Primer punto de la lista") == 4, "Las viñetas deben normalizarse a Markdown"

        # Con auditoría explícita (include_suppressed_lines=True), queda anotada en el frontmatter
        md_audit = pdf_to_markdown(pdf_path, os.path.join(temp_dir, "informe_audit.md"),
                                   options=Options(include_suppressed_lines=True))
        assert "lineas_suprimidas:" in md_audit, "Debe constar que lineas se han suprimido cuando se solicita"
        assert "CONFIDENCIAL" in md_audit, "La cabecera suprimida debe quedar registrada en modo auditoría"

        print("  -> PASSED: limpieza de cabeceras, pies y paginación")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_filtrado_imagenes_ruido_y_cabeceras():
    """Descarta líneas decorativas, artefactos e imágenes de cabecera repetitivas."""
    temp_dir = tempfile.mkdtemp(prefix="pdfmd_noise_")
    try:
        # 1. Imagen de cabecera (logotipo de 60x60)
        img_header = os.path.join(temp_dir, "header_logo.png")
        Image.new("RGB", (60, 60), color=(20, 40, 80)).save(img_header)

        # 2. Barra divisoria horizontal (400x3 px)
        img_bar = os.path.join(temp_dir, "barra.png")
        Image.new("RGB", (400, 3), color=(100, 100, 100)).save(img_bar)

        # 3. Imagen real de contenido en el cuerpo (120x120 px)
        img_content = os.path.join(temp_dir, "content.png")
        Image.new("RGB", (120, 120), color=(200, 50, 50)).save(img_content)

        pdf_path = os.path.join(temp_dir, "documento_con_ruido.pdf")
        doc = fitz.open()
        for i in range(1, 4):
            page = doc.new_page(width=595, height=842)
            # Cabecera repetitiva: logo y texto
            page.insert_image(fitz.Rect(50, 20, 90, 60), filename=img_header)
            page.insert_text((100, 45), "EMPRESA EJEMPLO - CABECERA CORPORATIVA", fontsize=9)
            # Cuerpo
            page.insert_text((50, 120), f"Capitulo {i}: Analisis del informe", fontsize=14)
            # Línea decorativa
            page.insert_image(fitz.Rect(50, 140, 450, 143), filename=img_bar)
            # Imagen de contenido solo en la página 2
            if i == 2:
                page.insert_image(fitz.Rect(50, 180, 170, 300), filename=img_content)
        doc.save(pdf_path)
        doc.close()

        out_md = os.path.join(temp_dir, "documento_con_ruido.md")
        md = pdf_to_markdown(pdf_path, out_md, options=Options(export_images=True, remove_headers_footers=True))

        # 1. No debe haber lineas_suprimidas en el frontmatter
        assert "lineas_suprimidas:" not in md, "El frontmatter no debe contener lineas_suprimidas"

        # 2. La barra horizontal con aspect ratio extremo no debe haberse insertado
        # 3. La imagen de cabecera repetitiva en el margen no debe haberse insertado en el cuerpo
        # 4. Solo la imagen de contenido real de la página 2 debe estar presente
        assert md.count("![Imagen") == 1, f"Debe extraerse solo 1 imagen (la de contenido), se encontraron {md.count('![Imagen')}"
        assert "(pág. 2)" in md, "La imagen conservada debe ser la del cuerpo de la página 2"

        print("  -> PASSED: filtrado de imágenes inservibles y logotipos de cabecera")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def run_all():
    print("--- PRUEBAS UNITARIAS DE KIWI / pdfmd ---")
    test_ecuaciones()
    test_numeros_de_pagina()
    test_defragmentacion_respeta_tablas()
    test_tabla_espaciada_rechaza_prosa()
    test_normalizacion_de_vinetas()
    test_cabecera_fuera_del_orden_de_extraccion()
    test_titular_partido_con_firma_y_entradilla()
    test_flags_fuente_pymupdf()
    test_vinetas_doble_guion_y_listas_partidas()
    test_subtitulo_negrita_no_se_funde_con_parrafo()
    test_impresion_web_separa_articulo_de_anuncios()
    test_impresion_web_ocrmypdf_lineas_separadas()
    test_yaml_escapado()
    test_ruta_visible()
    test_nombres_de_salida_unicos()
    test_deduplicacion_de_imagenes()
    test_limpieza_de_cabeceras_y_pies()
    test_filtrado_imagenes_ruido_y_cabeceras()
    print("[OK] TODAS LAS PRUEBAS UNITARIAS PASARON CON EXITO")


if __name__ == "__main__":
    run_all()
