# -*- coding: utf-8 -*-
"""
pdfmd.render — Renderizado de Markdown estructurado con YAML Frontmatter, bloques de código, tablas y assets.
"""

import hashlib
import os
import re
from typing import Callable, Dict, List, Optional
from pdfmd.models import Block, DocumentMetadata, Footnote, Line, Options, PageText, Span
from pdfmd.utils import process_image_bytes

_RE_LEADING_HASH = re.compile(r"^(#{1,6})(\s)")


_AVISO = "AVISO DE CONVERSION"
AVISO_SIN_CAPA_TEXTO = f"""> **{_AVISO}:** este PDF no tiene capa de texto utilizable. El contenido
> siguiente puede estar incompleto o ser incorrecto. Verificar contra el original."""


def render_span(span: Span) -> str:
    txt = span.text
    if not txt:
        return ""
    if txt.strip().startswith("$") and txt.strip().endswith("$"):
        return txt

    is_b = span.bold
    is_i = span.italic
    is_m = span.monospace

    cleaned = txt.strip()
    if not cleaned:
        return txt

    # Se conserva la sangria real, no un unico espacio: la anidacion de una
    # lista se codifica precisamente en cuantos espacios lleva delante, y
    # colapsarlos convertiria una sublista en un item del mismo nivel.
    leading_space = txt[:len(txt) - len(txt.lstrip())]
    trailing_space = txt[len(txt.rstrip()):]

    if is_m:
        cleaned = f"`{cleaned}`"
    if is_b and is_i:
        cleaned = f"***{cleaned}***"
    elif is_b:
        cleaned = f"**{cleaned}**"
    elif is_i:
        cleaned = f"*{cleaned}*"

    return f"{leading_space}{cleaned}{trailing_space}"


def _url_markdown(url: str) -> str:
    """Envuelve entre <> las URLs con parentesis o espacios, que romperian el enlace."""
    if any(c in url for c in "() <>"):
        return "<" + url.replace(">", "%3E") + ">"
    return url


def render_link(texto: str, url: str, options: Optional[Options] = None,
                obsidian_wikilinks: Optional[bool] = None) -> str:
    """
    Emite un enlace Markdown o Wikilink de Obsidian a partir del texto anclado y su destino.

    Si el ancla no sirve como texto visible (esta vacia o es la propia URL) se
    emite la URL suelta: perder el ancla es aceptable, perder la URL no.
    """
    visible = texto.strip()
    if not visible or visible.rstrip("/") == url.rstrip("/"):
        return f"<{url}>"

    use_wikilinks = obsidian_wikilinks if obsidian_wikilinks is not None else (
        getattr(options, "obsidian_wikilinks", False) if options else False
    )

    # Soporte para Wikilinks de Obsidian en enlaces internos / relativos
    if use_wikilinks and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://|^mailto:", url):
        destino = url
        if destino.lower().endswith((".md", ".pdf")):
            destino = os.path.splitext(destino)[0]
        elif "#" in destino:
            partes = destino.split("#", 1)
            fich = partes[0]
            if fich.lower().endswith((".md", ".pdf")):
                fich = os.path.splitext(fich)[0]
            destino = f"{fich}#{partes[1]}" if fich else f"#{partes[1]}"

        if visible == destino or (destino.startswith("#") and visible == destino[1:]):
            return f"[[{destino}]]"
        return f"[[{destino}|{visible}]]"

    # Los corchetes del ancla cerrarian el enlace antes de tiempo
    visible = visible.replace("[", r"\[").replace("]", r"\]")
    return f"[{visible}]({_url_markdown(url)})"


def _coalesce_style_spans(spans: List[Span]) -> List[Span]:
    """Fusiona spans consecutivos del mismo estilo (incluso separados por un espacio neutro)."""
    if len(spans) < 2:
        return spans

    def _is_math(sp: Span) -> bool:
        t = sp.text.strip()
        return len(t) >= 2 and t.startswith("$") and t.endswith("$")

    def _style_key(sp: Span):
        return (sp.bold, sp.italic, sp.monospace)

    merged: List[Span] = []
    i = 0
    while i < len(spans):
        sp = spans[i]
        if (merged and not _is_math(merged[-1]) and not _is_math(sp)
                and _style_key(merged[-1]) == _style_key(sp)):
            merged[-1] = Span(
                text=merged[-1].text + sp.text,
                size=merged[-1].size,
                bold=merged[-1].bold,
                italic=merged[-1].italic,
                monospace=merged[-1].monospace,
                font=merged[-1].font,
                bbox=merged[-1].bbox,
                link=merged[-1].link,
            )
            i += 1
            continue
        # Espacio neutro entre dos spans con idéntico estilo de énfasis
        if (merged and not sp.text.strip() and i + 1 < len(spans)
                and not _is_math(merged[-1]) and not _is_math(spans[i + 1])
                and any(_style_key(merged[-1]))
                and _style_key(merged[-1]) == _style_key(spans[i + 1])):
            nxt = spans[i + 1]
            merged[-1] = Span(
                text=merged[-1].text + sp.text + nxt.text,
                size=merged[-1].size,
                bold=merged[-1].bold,
                italic=merged[-1].italic,
                monospace=merged[-1].monospace,
                font=merged[-1].font,
                bbox=merged[-1].bbox,
                link=merged[-1].link,
            )
            i += 2
            continue
        merged.append(sp)
        i += 1
    return merged


def render_line(line: Line, options: Optional[Options] = None) -> str:
    """
    Renderiza una linea agrupando los spans consecutivos que comparten destino,
    para que un enlace repartido en varios spans salga como un unico ancla.
    """
    partes: List[str] = []
    grupo: List[Span] = []
    url_actual = ""

    def _volcar():
        if not grupo:
            return
        render = "".join(render_span(sp) for sp in _coalesce_style_spans(grupo))
        if url_actual:
            izq = " " if render.startswith(" ") else ""
            der = " " if render.endswith(" ") else ""
            partes.append(f"{izq}{render_link(render, url_actual, options)}{der}")
        else:
            partes.append(render)

    for sp in line.spans:
        url = getattr(sp, "link", "") or ""
        if url != url_actual:
            _volcar()
            grupo = []
            url_actual = url
        grupo.append(sp)
    _volcar()
    return "".join(partes)


def to_obsidian_callout(lines_text: List[str]) -> List[str]:
    """
    Convierte un conjunto de líneas en un callout de Obsidian (> [!NOTE], > [!WARNING], etc.)
    detectando prefijos semánticos comunes (Nota, Advertencia, Importante, etc.).
    """
    if not lines_text:
        return []

    callout_map = {
        ("nota", "note", "nb"): "NOTE",
        ("advertencia", "warning", "aviso", "atención", "atencion", "cuidado"): "WARNING",
        ("importante", "important"): "IMPORTANT",
        ("consejo", "tip", "sugerencia", "pista"): "TIP",
        ("peligro", "danger", "error"): "DANGER",
        ("ejemplo", "example"): "EXAMPLE",
        ("información", "informacion", "info"): "INFO",
        ("cita", "quote"): "QUOTE",
    }

    primer_texto = lines_text[0].lstrip("> ").strip()
    m_existente = re.match(r"^\[!([A-Za-z]+)\]\s*(.*)", primer_texto)
    if m_existente:
        return [f"> {l.lstrip('> ').strip()}" for l in lines_text]

    tipo_encontrado = None
    resto_primera_linea = primer_texto

    m = re.match(r"^([A-Za-záéíóúÁÉÍÓÚñÑ]+)[:\s\-–—]\s*(.*)", primer_texto)
    if m:
        palabra = m.group(1).lower()
        for keys, tag in callout_map.items():
            if palabra in keys:
                tipo_encontrado = tag
                resto_primera_linea = m.group(2).strip()
                break

    if not tipo_encontrado:
        tipo_encontrado = "NOTE"

    res = [f"> [!{tipo_encontrado}]"]
    if resto_primera_linea:
        res.append(f"> {resto_primera_linea}")
    for l in lines_text[1:]:
        clean_l = l.lstrip("> ").strip()
        if clean_l:
            res.append(f"> {clean_l}")
    return res


def escape_markdown_line(text: str) -> str:
    """Neutraliza caracteres que convertirían una línea de texto en otra construcción."""
    return _RE_LEADING_HASH.sub(r"\\\1\2", text)


def render_table(table_data: List[List[str]]) -> str:
    if not table_data:
        return ""
    cols_count = max(len(r) for r in table_data)
    if cols_count == 0:
        return ""

    # Normalizar columnas y calcular ancho máximo para alineación visual
    norm_rows = []
    col_widths = [4] * cols_count

    for r in table_data:
        norm_r = [c.replace("\n", " ").replace("|", "\\|").strip() for c in r]
        if len(norm_r) < cols_count:
            norm_r.extend([""] * (cols_count - len(norm_r)))
        norm_rows.append(norm_r)
        for i, val in enumerate(norm_r):
            col_widths[i] = max(col_widths[i], len(val))

    header = norm_rows[0]
    body = norm_rows[1:]

    lines = []
    # Fila cabecera
    h_padded = [header[i].ljust(col_widths[i]) for i in range(cols_count)]
    lines.append("| " + " | ".join(h_padded) + " |")

    # Fila separadora
    sep = ["-" * max(3, col_widths[i]) for i in range(cols_count)]
    lines.append("| " + " | ".join(sep) + " |")

    # Filas de datos
    for row in body:
        r_padded = [row[i].ljust(col_widths[i]) for i in range(cols_count)]
        lines.append("| " + " | ".join(r_padded) + " |")

    return "\n".join(lines)


def yaml_quote(value: str) -> str:
    """Escapa un valor para que no rompa el bloque YAML del frontmatter."""
    cleaned = " ".join(str(value).split())
    cleaned = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{cleaned}"'


def yaml_lista(valores: List[str]) -> str:
    """Serializa una lista de cadenas en formato YAML de una linea."""
    if not valores:
        return "[]"
    return "[" + ", ".join(yaml_quote(v) for v in valores) + "]"


def merge_adjacent_markdown_links(text: str) -> str:
    """
    Combina enlaces Markdown idénticos contiguos que fueron generados span a span
    o línea a línea, incluyendo URLs envueltas en <...> por contener paréntesis.
    Ejemplo: [The](url) [Disinformation](url) -> [The Disinformation](url)
    """
    if not text or "[" not in text or "](" not in text:
        return text
    pattern = re.compile(r'\]\((<[^>\n]+>|[^)\n]+)\)[ \t]*\[(?=[^\]\n]+\]\(\1\))')
    while True:
        new_text = pattern.sub(' ', text)
        if new_text == text:
            break
        text = new_text
    return text


def merge_adjacent_emphasis(text: str) -> str:
    """Combina énfasis idénticos contiguos entre líneas (*a* *b* -> *a b*, **a** **b** -> **a b**)."""
    if not text or "*" not in text:
        return text
    for delim in ("***", "**", "*"):
        esc = re.escape(delim)
        pat = re.compile(rf"(?<=\S)(?<!\*){esc}(?!\*)[ \t]+(?<!\*){esc}(?!\*)(?=\S)")
        text = pat.sub(" ", text)
    return text


_RE_LIST_ITEM = re.compile(
    r"^(?:\s*[-*+]\s+|\s*\d+[\.\)]\s+|\s*-\s*\[[ xX]\]\s+|\s*[a-zA-Z][\.\)]\s+|\s*<a id=\"referencia-\d+\"></a>)"
)


def join_clean_text_lines(lines: List[str]) -> str:
    """
    Une líneas consecutivas de un mismo párrafo de prosa (incluidas las líneas
    de continuación de un elemento de lista o párrafo numerado) respetando
    elementos de lista, citas y sangrías.
    """
    if not lines:
        return ""
    partes = []
    parrafo_actual = []

    def _limpiar(txt: str) -> str:
        return merge_adjacent_emphasis(merge_adjacent_markdown_links(txt))

    for l in lines:
        stripped = l.strip()
        if not stripped:
            if parrafo_actual:
                partes.append(_limpiar(" ".join(parrafo_actual)))
                parrafo_actual = []
            continue
        es_lista = bool(_RE_LIST_ITEM.match(l))
        es_cita = stripped.startswith(">")
        es_regla = stripped == "---" or stripped.startswith("![")

        if es_cita or es_regla:
            if parrafo_actual:
                partes.append(_limpiar(" ".join(parrafo_actual)))
                parrafo_actual = []
            partes.append(_limpiar(l.rstrip()))
        elif es_lista:
            if parrafo_actual:
                partes.append(_limpiar(" ".join(parrafo_actual)))
            parrafo_actual = [l.rstrip()]
        else:
            parrafo_actual.append(stripped)

    if parrafo_actual:
        partes.append(_limpiar(" ".join(parrafo_actual)))

    return "\n".join(partes)


def generate_yaml_frontmatter(metadata: Optional[DocumentMetadata], input_pdf_path: str,
                               options: Optional[Options] = None) -> str:
    """Genera el bloque YAML de metadatos para Obsidian/Jekyll/Pandoc."""
    if not metadata:
        return ""

    source_name = metadata.filename or os.path.basename(input_pdf_path)
    title = metadata.title or os.path.splitext(source_name)[0]

    if options and options.clean_mode:
        lines = ["---", f"title: {yaml_quote(title)}"]
        if metadata.author:
            lines.append(f"author: {yaml_quote(metadata.author)}")
        if metadata.creation_date:
            lines.append(f"date: {yaml_quote(metadata.creation_date)}")
        if metadata.subject:
            lines.append(f"subject: {yaml_quote(metadata.subject)}")
        if metadata.keywords:
            lines.append(f"keywords: {yaml_quote(metadata.keywords)}")
        if metadata.page_count:
            lines.append(f"pages: {metadata.page_count}")
        if metadata.url_origen:
            lines.append(f"url_origen: {yaml_quote(metadata.url_origen)}")
        # La huella permite emparejar el .md con su PDF tambien en modo limpio
        if metadata.sha256_pdf:
            lines.append(f"sha256_pdf: {yaml_quote(metadata.sha256_pdf)}")
        lines.append("---\n")
        return "\n".join(lines)

    lines = ["---", f"title: {yaml_quote(title)}"]
    if metadata.author:
        lines.append(f"author: {yaml_quote(metadata.author)}")
    if metadata.subject:
        lines.append(f"subject: {yaml_quote(metadata.subject)}")
    if metadata.keywords:
        lines.append(f"keywords: {yaml_quote(metadata.keywords)}")
    if metadata.creation_date:
        lines.append(f"creation_date: {yaml_quote(metadata.creation_date)}")
    if metadata.page_count:
        lines.append(f"pages: {metadata.page_count}")
    lines.append(f"source_file: {yaml_quote(source_name)}")
    # Cadena de procedencia: permite verificar dentro de anos que el .md y el PDF
    # siguen siendo el mismo documento.
    if metadata.url_origen:
        lines.append(f"url_origen: {yaml_quote(metadata.url_origen)}")
    if metadata.fecha_captura:
        lines.append(f"fecha_captura: {yaml_quote(metadata.fecha_captura)}")
    if metadata.fecha_archivo:
        lines.append(f"fecha_archivo: {yaml_quote(metadata.fecha_archivo)}")
    if metadata.fecha_conversion:
        lines.append(f"fecha_conversion: {yaml_quote(metadata.fecha_conversion)}")
    if metadata.sha256_pdf:
        lines.append(f"sha256_pdf: {yaml_quote(metadata.sha256_pdf)}")
    # La URL nunca se inventa: si no consta, consta que no consta.
    if not metadata.url_origen:
        lines.append("url_origen: null")
    if metadata.idioma:
        lines.append(f"idioma: {yaml_quote(metadata.idioma)}")

    # Diagnostico de la conversion: permite decidir de que ficheros fiarse sin
    # abrir el PDF, y auditar despues que se suprimio del cuerpo.
    lines.append(f"chars_extraidos: {metadata.chars_extraidos}")
    lines.append(f"chars_por_pagina: {metadata.chars_por_pagina}")
    lines.append(f"capa_texto: {yaml_quote(metadata.capa_texto or 'nativa')}")
    lines.append(f"ocr_motor: {yaml_quote(metadata.ocr_motor)}" if metadata.ocr_motor
                 else "ocr_motor: null")
    if metadata.ocr_modo:
        lines.append(f"ocr_modo: {yaml_quote(metadata.ocr_modo)}")
    lines.append(f"enlaces: {metadata.enlaces}")
    incluir_suprimidas = options.include_suppressed_lines if options else False
    if incluir_suprimidas and metadata.lineas_suprimidas:
        lines.append(f"lineas_suprimidas: {yaml_lista(metadata.lineas_suprimidas)}")
    if metadata.avisos:
        lines.append(f"avisos: {yaml_lista(metadata.avisos)}")
    lines.append('generator: "KIWI (pdfmd)"')
    lines.append("---\n")
    return "\n".join(lines)


def _export_image(block: Block, options: Options, assets_abs_dir: str, assets_rel_dir: str,
                  cache: Dict[str, str], counter: int,
                  log_cb: Optional[Callable[[str], None]] = None):
    """
    Guarda la imagen de un bloque en la carpeta de assets y devuelve (ruta_relativa, es_nueva).
    Las imágenes repetidas (logotipos, marcas de agua) reutilizan el mismo fichero.
    """
    digest = hashlib.sha1(block.image_bytes).hexdigest()
    if options.dedupe_images and digest in cache:
        return cache[digest], False

    try:
        raw_bytes, ext = process_image_bytes(block.image_bytes, block.image_ext)
        img_filename = f"img_p{block.page_num}_{counter}.{ext}"
        os.makedirs(assets_abs_dir, exist_ok=True)
        with open(os.path.join(assets_abs_dir, img_filename), "wb") as f_img:
            f_img.write(raw_bytes)
    except OSError as ex:
        if log_cb:
            log_cb(f"No se pudo guardar una imagen de la página {block.page_num}: {ex}")
        return None, False

    rel_path = f"{assets_rel_dir}/{img_filename}"
    cache[digest] = rel_path
    return rel_path, True


def render_footnotes(footnotes: List[Footnote]) -> str:
    """
    Emite las definiciones de notas al pie al final del documento.

    Las ancladas usan la sintaxis nativa `[^N]: texto`, que Obsidian, Pandoc y
    GitHub renderizan al pie con enlaces en ambos sentidos. Las que no se pudieron
    enlazar van a un apartado propio en texto plano: una definicion huerfana, sin
    su llamada en el cuerpo, puede no renderizarse y desapareceria en silencio.
    """
    if not footnotes:
        return ""

    partes = []
    ancladas = [n for n in footnotes if n.anclada]
    sueltas = [n for n in footnotes if not n.anclada]

    if ancladas:
        partes.append("\n".join(f"[^{n.numero}]: {n.texto}" for n in ancladas))

    if sueltas:
        bloque = ["## Notas sin ancla", "",
                  "*Notas recogidas del pie del PDF cuya llamada no pudo localizarse en el texto.*", ""]
        bloque.extend(f"{n.numero}. {n.texto} *(pág. {n.page_num})*" for n in sueltas)
        partes.append("\n".join(bloque))

    return "\n\n".join(partes)


def render_document(
    pages: List[PageText],
    output_md_path: str,
    options: Options,
    metadata: Optional[DocumentMetadata] = None,
    log_cb: Optional[Callable[[str], None]] = None
) -> str:
    """Renderiza todas las páginas a un string Markdown estructurado."""
    out_dir = os.path.dirname(os.path.abspath(output_md_path))
    base_name = os.path.splitext(os.path.basename(output_md_path))[0]
    assets_rel_dir = f"{base_name}_assets"
    assets_abs_dir = os.path.join(out_dir, assets_rel_dir)

    md_sections = []
    # Un fallo de capa de texto tiene que ser imposible de pasar por alto: el
    # frontmatter se lee si se busca, esto se ve al abrir el fichero.
    if (options.warn_no_text_layer and not options.clean_mode and metadata is not None
            and metadata.capa_texto == "ausente"):
        md_sections.append(AVISO_SIN_CAPA_TEXTO)

    image_counter = 1      # Índice del siguiente fichero nuevo en _assets
    image_shown = 0        # Imágenes insertadas en el documento (incluye repeticiones)
    image_cache: Dict[str, str] = {}
    reused_images = 0

    # 1. Bloques por página
    for page in pages:
        page_md_blocks = []

        # Marca de corte entre los créditos y el cuerpo del documento
        if options.mark_cover_end and not options.clean_mode and page.fin_de_portada:
            page_md_blocks.append("<!-- fin-de-portada -->")

        # Ancla de citación: el número real de página del PDF, en comentario HTML
        # para que no ensucie el render. Una página vacía no lleva marca: el
        # número de la siguiente sigue siendo el real, y no se ensucia el texto.
        if options.page_markers and not options.clean_mode and page.blocks:
            page_md_blocks.append(f"<!-- p.{page.page_num} -->")

        for b in page.blocks:
            if b.block_type == "heading":
                prefix = "#" * max(1, min(6, b.heading_level or 1))
                text = merge_adjacent_markdown_links(b.text().strip())
                page_md_blocks.append(f"{prefix} {text}")

            elif b.block_type == "table":
                t_str = render_table(b.table_data or [])
                if t_str:
                    page_md_blocks.append(t_str)

            elif b.block_type == "code":
                code_lines = [l.text() for l in b.lines]
                code_content = "\n".join(code_lines)
                page_md_blocks.append(f"```{b.code_lang}\n{code_content}\n```")

            elif b.block_type == "quote":
                if options.obsidian_callouts:
                    quote_lines = [l.text() for l in b.lines]
                    page_md_blocks.append("\n".join(to_obsidian_callout(quote_lines)))
                else:
                    quote_lines = [f"> {l.text().lstrip('> ').strip()}" for l in b.lines]
                    page_md_blocks.append("\n".join(quote_lines))

            elif b.block_type == "image":
                if options.export_images and b.image_bytes:
                    rel_path, is_new = _export_image(b, options, assets_abs_dir, assets_rel_dir,
                                                     image_cache, image_counter, log_cb)
                    if rel_path:
                        image_shown += 1
                        page_md_blocks.append(f"![Imagen {image_shown} (pág. {b.page_num})]({rel_path})")
                        if is_new:
                            image_counter += 1
                        else:
                            reused_images += 1

            else:  # Texto normal o listas
                rendered_lines = [escape_markdown_line(render_line(l, options)) for l in b.lines]
                if (options.obsidian_callouts and b.block_type == "text" and rendered_lines and
                        re.match(r"^(Nota|Note|Advertencia|Warning|Importante|Important|Aviso|Consejo|Tip|Peligro|Danger)[:\s\-–—]", rendered_lines[0].strip(), re.I)):
                    page_md_blocks.append("\n".join(to_obsidian_callout(rendered_lines)))
                else:
                    joined_text = join_clean_text_lines(rendered_lines)
                    if joined_text:
                        page_md_blocks.append(joined_text)

        page_content = "\n\n".join(page_md_blocks).strip()
        if page_content:
            md_sections.append(page_content)

    if reused_images and log_cb:
        log_cb(f"Imágenes repetidas reutilizadas sin duplicar fichero: {reused_images}")

    separator = "\n\n" if options.clean_mode else ("\n\n---\n\n" if options.insert_page_breaks else "\n\n")
    final_body = separator.join(md_sections)

    # 2. Todas las notas al pie del documento, al final y numeradas de corrido
    bloque_notas = render_footnotes([n for page in pages for n in page.footnotes])
    if bloque_notas:
        sep_notas = "\n\n" if options.clean_mode else "\n\n---\n\n"
        final_body = f"{final_body}{sep_notas}{bloque_notas}"

    if options.clean_mode:
        final_body = re.sub(r"\n{3,}", "\n\n", final_body)
        final_body = "\n".join(l.rstrip() for l in final_body.splitlines())

    if options.include_frontmatter:
        fm = generate_yaml_frontmatter(metadata, output_md_path, options=options)
        if fm:
            return f"{fm}\n\n{final_body}\n"

    return final_body + "\n"
