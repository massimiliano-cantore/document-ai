"""Acquisizione: PDF o foto -> immagini di pagina, raggruppate in documenti.

Un PDF puo' contenere piu' documenti (es. piu' schede, ognuna con fronte e retro) e pagine estranee (DDT, bianche).
Il raggruppamento usa una regola semplice e tollerante:
  - una pagina "di inizio" (riconosciuta da parole chiave nella parte alta) apre un nuovo documento;
  - le pagine successive, se non sono un nuovo inizio e non sono vuote, vengono attaccate al documento aperto
    (fino a `max_pagine`), cosi' il retro non si perde anche se e' scritto fino in cima.
Se le parole chiave non sono configurate, ogni file e' un documento (comportamento piu' sicuro).
"""
from __future__ import annotations

import io
import os

import numpy as np
from PIL import Image, ImageOps

ESTENSIONI_IMMAGINE = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
LATO_MAX = 1800  # lato lungo massimo delle immagini salvate (sufficiente per la scrittura a mano)


def _normalizza(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max(img.size) > LATO_MAX:
        img.thumbnail((LATO_MAX, LATO_MAX), Image.LANCZOS)
    return img


def pagine_da_file(percorso: str, dpi: int = 150) -> list[Image.Image]:
    est = os.path.splitext(percorso)[1].lower()
    if est == ".pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(percorso)
        return [_normalizza(pdf[i].render(scale=dpi / 72).to_pil()) for i in range(len(pdf))]
    if est in ESTENSIONI_IMMAGINE:
        img = Image.open(percorso)
        out = []
        for i in range(getattr(img, "n_frames", 1)):  # TIFF multipagina
            img.seek(i)
            out.append(_normalizza(img.copy()))
        return out
    raise ValueError(f"Formato non supportato: {percorso}")


def pagina_vuota(img: Image.Image, soglia: float = 0.0015) -> bool:
    g = np.asarray(img.convert("L").resize((400, 560)))
    return (g < 160).mean() < soglia


def testo_alto(img: Image.Image) -> str:
    """OCR veloce della parte alta (serve solo a riconoscere l'inizio di un documento). Facoltativo: richiede tesseract."""
    try:
        import pytesseract
    except ImportError:
        return ""
    w, h = img.size
    try:
        return pytesseract.image_to_string(img.crop((0, 0, w, int(h * 0.15))).convert("L"), lang="ita+eng").upper()
    except Exception:
        return ""


def raggruppa(pagine: list[Image.Image], parole_inizio: list[str] | None, max_pagine: int = 2) -> list[list[Image.Image]]:
    pagine = [p for p in pagine if not pagina_vuota(p)]
    if not parole_inizio or not pagine:
        return [pagine] if pagine else []
    if not ocr_disponibile():
        print("ATTENZIONE: tesseract/pytesseract non disponibile: ogni file viene trattato come un unico documento")
        return [pagine]
    chiavi = [k.upper().replace(" ", "") for k in parole_inizio]
    documenti, aperto = [], None
    for p in pagine:
        t = testo_alto(p).replace(" ", "")
        if any(k in t for k in chiavi):
            aperto = [p]
            documenti.append(aperto)
        elif aperto is not None and len(aperto) < max_pagine:
            aperto.append(p)
        # altrimenti: pagina estranea (es. DDT) -> scartata
    return documenti or [pagine[:max_pagine]]  # nessuna pagina riconosciuta: si tiene il file come un documento


def ocr_disponibile() -> bool:
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def in_jpeg(img: Image.Image, qualita: int = 85) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=qualita)
    return buf.getvalue()
