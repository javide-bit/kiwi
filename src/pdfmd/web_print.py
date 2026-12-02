"""Retira el cromo de impresiones web reconocibles por sus márgenes de navegador."""

import re
from collections import Counter

from pdfmd.models import Block, DocumentMetadata, Line, PageText, Span


_HEADER = re.compile(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4},?\s+\d{1,2}:\d{2}\s+(.+)$")
_FOOTER = re.compile(r"^(https?://\S+)\s+(\d+)\s*/\s*\d+$", re.IGNORECASE)
_ARTICLE_END = re.compile(r"^[^\w\s]*[¿é]?te ha gustado (?:este|el) (?:art[ií]culo|reportaje)\?", re.I)
_AD_CONTROL = re.compile(r"^(?:close ad|cerrar (?:anuncio|publicidad)|advertisement|publicidad)$", re.I)
_SPONSOR = re.compile(r"\b(?:patrocinad[oa] por|sponsored by)\b", re.I)
_BYLINE = re.compile(r"^[‘'’]?[A-ZÁÉÍÓÚÜÑ][\w’'-]+(?:\s+[A-ZÁÉÍÓÚÜÑ][\w’'-]+){1,3}$")
_PLAYER_TIME = re.compile(r"^[−-]?\d{1,2}[:.]?\d{2}\s*(?:[\w()»♪]{0,4})?$", re.I)
_BIO_MORE = re.compile(r"\bver\s+m[aá]s\b", re.I)


def _title_key(text: str) -> str:
    return re.sub(r"[^\w]", "", text.casefold())


def _group_margin_rows(lines: list[Line]) -> list[list[Line]]:
    """Agrupa líneas que comparten banda horizontal (como fecha+título o URL+página en OCRmyPDF)."""
    ordered = sorted(lines, key=lambda line: (line.bbox[1], line.bbox[0]))
    rows: list[list[Line]] = []
    for line in ordered:
        if rows and abs(line.bbox[1] - rows[-1][0].bbox[1]) < 6.0:
            rows[-1].append(line)
        else:
            rows.append([line])
    for row in rows:
        row.sort(key=lambda line: line.bbox[0])
    return rows


def _header_matches(page: PageText, title_key: str) -> set[int]:
    """Devuelve los ids de líneas de cabecera de navegador que coinciden con el título."""
    top_lines = [
        line for block in page.blocks for line in block.lines
        if 0 < line.bbox[3] < page.height * 0.08 and line.text().strip()
    ]
    matched: set[int] = set()
    for row in _group_margin_rows(top_lines):
        joined = " ".join(line.text().strip() for line in row)
        match = _HEADER.fullmatch(joined)
        if match and _title_key(match[1]) == title_key:
            matched.update(id(line) for line in row)
    return matched


def _footer_matches(page: PageText) -> list[tuple[str, set[int]]]:
    """Devuelve pares (url, ids_de_lineas) de pies de navegador que coinciden con la página."""
    bottom_lines = [
        line for block in page.blocks for line in block.lines
        if line.bbox[1] > page.height * 0.90 and line.text().strip()
    ]
    found: list[tuple[str, set[int]]] = []
    for row in _group_margin_rows(bottom_lines):
        joined = " ".join(line.text().strip() for line in row)
        match = _FOOTER.fullmatch(joined)
        if match and int(match[2]) == page.page_num:
            found.append((match[1], {id(line) for line in row}))
    return found


def _is_prose(block: Block, page_width: float, skip_ids: set[int] | None = None) -> bool:
    """Reconoce bloques de prosa tanto agrupados por párrafo como línea a línea (OCRmyPDF)."""
    if not block.lines or block.block_type != "text":
        return False
    if skip_ids and all(id(line) in skip_ids for line in block.lines):
        return False
    text = block.text().strip()
    if len(block.lines) > 1 and len(text) >= 250:
        return True
    width = block.bbox[2] - block.bbox[0]
    return (width >= 0.55 * page_width and len(text) >= 70
            and not _AD_CONTROL.fullmatch(text) and not _SPONSOR.search(text))


def _related_cards(blocks: list[Block], page_width: float) -> set[int]:
    """Tarjetas entre párrafos con titular y firma en la misma sangría (y su miniatura)."""
    prose_idxs = [i for i, block in enumerate(blocks) if _is_prose(block, page_width)]
    if len(prose_idxs) < 2:
        return set()
    body_x0 = min(blocks[i].bbox[0] for i in prose_idxs)
    anchors = [
        i for i, block in enumerate(blocks)
        if block.lines and block.block_type == "text"
        and prose_idxs[0] <= i <= prose_idxs[-1]
        and abs(block.bbox[0] - body_x0) <= 0.05 * page_width
    ]
    cards: set[int] = set()
    for before, after in zip(anchors, anchors[1:]):
        text_mids = [(idx, blocks[idx]) for idx in range(before + 1, after) if blocks[idx].lines]
        if not (2 <= len(text_mids) <= 4):
            continue
        headline_idx, headline = text_mids[0]
        credits = text_mids[1:]
        if not (len(headline.lines) == 1 and len(headline.text().split()) >= 6
                and headline.bbox[0] - body_x0 > 0.10 * page_width):
            continue
        prev_box = headline.bbox
        valid_credits = True
        for _, credit in credits:
            if not (credit.lines
                    and 0 < credit.bbox[1] - prev_box[3] < 12
                    and abs(headline.bbox[0] - credit.bbox[0]) < 6
                    and all(_BYLINE.fullmatch(line.text().strip()) for line in credit.lines)):
                valid_credits = False
                break
            prev_box = credit.bbox
        if not valid_credits:
            continue
        cards.update(idx for idx, _ in text_mids)
        card_top = headline.bbox[1] - 12
        card_bottom = credits[-1][1].bbox[3] + 40
        for idx in range(before + 1, after):
            blk = blocks[idx]
            if blk.block_type == "image" and blk.bbox[1] >= card_top and blk.bbox[3] <= card_bottom:
                cards.add(idx)
    return cards


def _editorial_extras(page: PageText, ending: int | None) -> set[int]:
    if ending is None or ending < 0:
        return set()
    for index, block in enumerate(page.blocks):
        if ending >= len(block.lines):
            ending -= len(block.lines)
            continue
        if not index:
            return set()
        # Localiza el bloque de etiquetas inmediatamente previo al aviso (saltando posibles imágenes)
        tags_idx = index - 1
        while tags_idx >= 0 and not page.blocks[tags_idx].lines:
            tags_idx -= 1
        if tags_idx < 0:
            return set()
        tags = page.blocks[tags_idx]
        text = tags.text()
        if (len(tags.lines) > 4 or not 0 <= block.lines[ending].bbox[1] - tags.bbox[3] < 32
                or len(re.findall(r"[\[(]", text)) < 3 or len(re.findall(r"[\])]", text)) < 3):
            return set()
        extras = set(range(tags_idx, index))
        for previous in range(tags_idx - 1, max(-1, tags_idx - 5), -1):
            if page.blocks[previous].lines and _BIO_MORE.search(page.blocks[previous].text()):
                extras.update(range(previous, tags_idx))
                # Incluye avatar del autor si aparece justo junto a la biografía
                if previous > 0 and page.blocks[previous - 1].block_type == "image":
                    bio_box = page.blocks[previous].bbox
                    img_box = page.blocks[previous - 1].bbox
                    if abs(img_box[1] - bio_box[1]) < 20 and (img_box[2] - img_box[0]) < page.width * 0.20:
                        extras.add(previous - 1)
                break
        return extras
    return set()


def limpiar_impresion_web(pages: list[PageText], metadata: DocumentMetadata) -> bool:
    """Reconoce una impresión por títulos y URL concordantes en dos páginas."""
    title = _title_key(metadata.title)
    if len(title) < 20:
        return False

    urls = Counter()
    header_ids_by_page: dict[int, set[int]] = {}
    footer_matches_by_page: dict[int, list[tuple[str, set[int]]]] = {}
    for page in pages:
        h_ids = _header_matches(page, title)
        f_matches = _footer_matches(page)
        header_ids_by_page[page.page_num] = h_ids
        footer_matches_by_page[page.page_num] = f_matches
        if h_ids:
            urls.update({url for url, _ in f_matches})
    if not urls or urls.most_common(1)[0][1] < 2:
        return False
    url = urls.most_common(1)[0][0]
    if not metadata.url_origen:
        metadata.url_origen = url

    # Hay texto posterior al aviso editorial y evidencia repetida de anuncios.
    # Conservar un aviso aislado evita cortar artículos que lo citan.
    all_lines = [line.text().strip() for page in pages for block in page.blocks for line in block.lines]
    sponsored_after_end = 0
    end_index = None
    for i in range(len(all_lines) - 1, -1, -1):
        sponsored_after_end += bool(_SPONSOR.search(all_lines[i]))
        if sponsored_after_end >= 2 and _ARTICLE_END.match(all_lines[i]):
            end_index = i

    removed = set()
    line_index = 0
    article_ended = False
    for page in pages:
        extras = _editorial_extras(page, end_index - line_index if end_index is not None else None)
        header_ids = header_ids_by_page.get(page.page_num, set())
        footer_ids: set[int] = set()
        for f_url, f_ids in footer_matches_by_page.get(page.page_num, []):
            if f_url == url:
                footer_ids.update(f_ids)
        margin_ids = header_ids | footer_ids
        prose_blocks = [b for b in page.blocks if _is_prose(b, page.width, margin_ids)]
        first_paragraph = prose_blocks[0] if prose_blocks else None
        blocks = []
        for block_index, block in enumerate(page.blocks):
            if block_index in extras:
                if block.lines:
                    removed.update(l.text().strip() for l in block.lines)
                line_index += len(block.lines)
                continue
            lines = []
            for line in block.lines:
                text = line.text().strip()
                article_ended = article_ended or line_index == end_index
                line_index += 1
                # Un rótulo grande y breve en el extremo de la imagen, antes
                # del texto a ancho de página, suele venir de la capa de vídeo.
                overlay = (page.page_num == 1 and page.ocr_aplicado and first_paragraph is not None
                           and len(block.lines) == 1 and len(text.split()) <= 3
                           and page.height * 0.12 < line.bbox[1] < page.height * 0.40
                           and line.bbox[3] < first_paragraph.bbox[1]
                           and line.bbox[0] > page.width * 0.70
                           and line.avg_size >= 1.8 * first_paragraph.lines[0].avg_size)
                player = (page.page_num == 1 and first_paragraph is not None and len(block.lines) == 1
                          and 0 < first_paragraph.bbox[1] - line.bbox[3] < 0.05 * page.height
                          and line.bbox[0] > 0.83 * page.width
                          and _PLAYER_TIME.fullmatch(text))
                if (article_ended or id(line) in header_ids or id(line) in footer_ids
                        or _AD_CONTROL.fullmatch(text) or overlay or player):
                    removed.add(text)
                else:
                    lines.append(line)
            if lines or (not block.lines and not article_ended):
                block.lines = lines
                blocks.append(block)

        cards = _related_cards(blocks, page.width)
        removed.update(blocks[i].text().strip() for i in cards if blocks[i].lines)
        page.blocks = [b for i, b in enumerate(blocks) if i not in cards]

    first_page = next((page for page in pages if page.blocks), None)
    if first_page is not None and not any(
        _title_key(block.text()) == title for block in first_page.blocks if block.lines
    ):
        first_page.blocks.insert(0, Block(lines=[Line(spans=[Span(text=metadata.title)])],
                                         block_type="heading", heading_level=1,
                                         page_num=first_page.page_num))
    metadata.lineas_suprimidas = sorted(set(metadata.lineas_suprimidas) | (removed - {""}))
    return True
