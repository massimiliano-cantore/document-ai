"""Riconoscimento del tipo di documento (scheda, DDT, rapportino...), prima della lettura vera.

Tre metodi, in ordine (si usa il primo che decide):
  1. parole chiave: ogni configurazione puo' avere `riconoscimento: [parole]` cercate con OCR veloce (gratis, se c'e' tesseract)
  2. nome del file: `per_nome_file: {testo: tipo}` nel progetto (utile quando i file arrivano gia' ordinati in cartelle)
  3. modello economico (es. Claude Haiku) che guarda la prima pagina e sceglie tra i tipi configurati
Se nessuno decide, il tipo e' None: il documento va in revisione come "da classificare".
"""
from __future__ import annotations

import base64
import io
import json
import os
import re

from .acquisizione import ocr_disponibile, testo_alto


def _anteprima(img, lato=1100) -> str:
    im = img.copy().convert("RGB")
    im.thumbnail((lato, lato))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


class Classificatore:
    def __init__(self, tipi: dict, spec: dict | None):
        self.tipi = tipi                      # nome -> Config
        self.spec = spec or {}
        self.cli = None
        if self.spec.get("tipo") == "anthropic":
            import anthropic
            self.cli = anthropic.Anthropic(max_retries=5)

    def classifica(self, immagini, nome_file: str = "") -> tuple[str | None, str, float]:
        """-> (tipo o None, come e' stato deciso, costo)"""
        if len(self.tipi) == 1:
            return next(iter(self.tipi)), "unico tipo configurato", 0.0
        # 1. parole chiave con OCR
        if ocr_disponibile():
            t = testo_alto(immagini[0]).replace(" ", "")
            for nome, cfg in self.tipi.items():
                for k in cfg.dati.get("riconoscimento") or []:
                    if k.upper().replace(" ", "") in t:
                        return nome, f"parola chiave '{k}'", 0.0
        # 2. nome del file
        base = os.path.basename(nome_file).lower()
        for testo, nome in (self.spec.get("per_nome_file") or {}).items():
            if testo.lower() in base and nome in self.tipi:
                return nome, f"nome del file contiene '{testo}'", 0.0
        # 3. modello
        if self.cli:
            elenco = "\n".join(f'- "{n}": {c.dati.get("documento", n)}. {(c.dati.get("descrizione_documento") or "").strip()}'
                               for n, c in self.tipi.items())
            testo = (f"Che tipo di documento e' questa pagina? Scegli tra:\n{elenco}\n- \"altro\": nessuno dei precedenti.\n"
                     'Rispondi solo con JSON: {"tipo": "...", "sicuro": true/false}')
            try:
                r = self.cli.messages.create(model=self.spec["modello"], max_tokens=100, messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _anteprima(immagini[0])}},
                    {"type": "text", "text": testo}]}])
                g = "".join(b.text for b in r.content if b.type == "text")
                pin, pout = self.spec.get("prezzi", (1.0, 5.0))
                costo = (r.usage.input_tokens * pin + r.usage.output_tokens * pout) / 1e6
                m = re.search(r"\{.*\}", g, re.S)
                d = json.loads(m.group()) if m else {}
                if d.get("tipo") in self.tipi:
                    return d["tipo"], "modello" + ("" if d.get("sicuro", True) else " (poco sicuro)"), costo
                return None, f"il modello dice: {d.get('tipo', '?')}", costo
            except Exception as e:
                return None, "errore del classificatore: " + str(e)[:120], 0.0
        return None, "nessun metodo ha riconosciuto il tipo", 0.0
