"""Lettori: il modello che guarda le immagini e restituisce il JSON.

- anthropic: Claude via API (chiave in ANTHROPIC_API_KEY). La parte fissa del prompt va in cache.
- locale:    modello aperto (es. Qwen3-VL) con eventuale LoRA addestrato sul cliente, su GPU locale.
- finto:     restituisce letture plausibili senza chiamare nessun modello (per provare il flusso).
Tutti restituiscono un oggetto Lettura con il JSON, il testo grezzo, i token e il costo stimato.
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field

from .acquisizione import in_jpeg

# $ per milione di token (input, output). Da verificare sul listino del fornitore e aggiornare qui.
LISTINO = {"claude-sonnet-5": (3.0, 15.0), "claude-opus-5-5": (5.0, 25.0), "claude-haiku-4-5-20251001": (1.0, 5.0)}


@dataclass
class Lettura:
    dati: dict
    grezzo: str = ""
    modello: str = ""
    secondi: float = 0.0
    token_in: int = 0
    token_out: int = 0
    costo: float = 0.0
    errore: str | None = None
    extra: dict = field(default_factory=dict)


def estrai_json(testo: str) -> dict | None:
    m = re.search(r"\{.*", testo or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group())
    except Exception:
        try:
            from json_repair import repair_json
            v = json.loads(repair_json(m.group()))
            if isinstance(v, list):
                v = next((x for x in v if isinstance(x, dict)), None)
            return v if isinstance(v, dict) else None
        except Exception:
            return None


class LettoreAnthropic:
    def __init__(self, modello: str, chiave: str | None = None, max_token: int = 4000):
        import anthropic
        self.cli = anthropic.Anthropic(api_key=chiave, max_retries=5)
        self.modello, self.max_token = modello, max_token

    def leggi(self, immagini, prompt: str, focus: str | None = None) -> Lettura:
        fisso = [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}]
        imm = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(in_jpeg(i)).decode()}} for i in immagini]
        coda = [{"type": "text", "text": focus or "Leggi questo documento e restituisci solo il JSON."}]
        t = time.time()
        try:
            r = self.cli.messages.create(model=self.modello, max_tokens=self.max_token,
                                         messages=[{"role": "user", "content": fisso + imm + coda}])
        except Exception as e:
            return Lettura({}, modello=self.modello, errore=str(e)[:300], secondi=time.time() - t)
        g = "".join(b.text for b in r.content if b.type == "text")
        u = r.usage
        pin, pout = LISTINO.get(self.modello, (3.0, 15.0))
        costo = (u.input_tokens * pin + (getattr(u, "cache_creation_input_tokens", 0) or 0) * pin * 1.25
                 + (getattr(u, "cache_read_input_tokens", 0) or 0) * pin * 0.1 + u.output_tokens * pout) / 1e6
        return Lettura(estrai_json(g) or {}, g, self.modello, time.time() - t, u.input_tokens, u.output_tokens, costo,
                       None if estrai_json(g) is not None else "risposta non in formato JSON")


class LettoreLocale:
    """Modello aperto su GPU locale (richiede: unsloth oppure transformers + bitsandbytes)."""

    def __init__(self, modello: str, lora: str | None = None, max_token: int = 2000):
        from unsloth import FastVisionModel
        self.model, self.tok = FastVisionModel.from_pretrained(lora or modello, load_in_4bit=True)
        FastVisionModel.for_inference(self.model)
        self.nome, self.max_token = lora or modello, max_token

    def leggi(self, immagini, prompt: str, focus: str | None = None) -> Lettura:
        import torch
        imm = [i.convert("RGB").resize((896, 1267)) for i in immagini]
        msg = [{"role": "user", "content": [{"type": "image", "image": x} for x in imm] + [{"type": "text", "text": prompt}]}]
        inp = self.tok(imm, self.tok.apply_chat_template(msg, add_generation_prompt=True), add_special_tokens=False,
                       return_tensors="pt").to("cuda")
        t = time.time()
        with torch.no_grad():
            out = self.model.generate(**inp, max_new_tokens=self.max_token, do_sample=False, use_cache=True)
        g = self.tok.batch_decode(out[:, inp["input_ids"].shape[1]:], skip_special_tokens=True)[0]
        d = estrai_json(g)
        return Lettura(d or {}, g, self.nome, time.time() - t, errore=None if d is not None else "risposta non in formato JSON")


def impronta(img) -> int:
    """Impronta visiva della pagina (816 bit): resiste a compressione JPEG e piccoli cambi di risoluzione."""
    import numpy as np
    g = np.asarray(img.convert("L").resize((24, 34)), dtype=float)
    bits = (g > g.mean()).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


class LettoreFinto:
    """Lettore dimostrativo, senza modelli e senza costi.
    - dati: una lettura fissa, uguale per ogni documento;
    - archivio: {impronta della prima pagina: lettura}; si sceglie la lettura del documento piu' somigliante."""

    def __init__(self, dati: dict | None = None, nome: str = "finto", archivio: dict | None = None):
        self.dati, self.nome, self.archivio = dati, nome, archivio or {}

    def leggi(self, immagini, prompt: str, focus: str | None = None) -> Lettura:
        d = self.dati
        if self.archivio and immagini:
            k = impronta(immagini[0])
            dist, d = min(((bin(k ^ h).count("1"), v) for h, v in self.archivio.items()), key=lambda x: x[0])
            if dist > 40:
                d = {}
        d = json.loads(json.dumps(d or {}))
        return Lettura(d, json.dumps(d, ensure_ascii=False), self.nome, 0.01,
                       errore=None if d else "documento non presente nelle letture dimostrative")


def crea(spec: dict | None):
    if not spec:
        return None
    tipo = spec.get("tipo", "finto")
    if tipo == "anthropic":
        return LettoreAnthropic(spec["modello"], spec.get("chiave"))
    if tipo == "locale":
        return LettoreLocale(spec["modello"], spec.get("lora"))
    import os
    base = spec.get("_base", ".")
    dati, archivio = spec.get("dati"), {}
    if spec.get("file"):  # demo: {chiave: lettura} oppure {"documenti": [{"file": pdf, chiave: lettura}, ...]}
        p = spec["file"] if os.path.isabs(spec["file"]) else os.path.join(base, spec["file"])
        contenuto = json.load(open(p, encoding="utf-8"))
        if "documenti" in contenuto:
            from .acquisizione import pagine_da_file
            for e in contenuto["documenti"]:
                f = os.path.join(os.path.dirname(p), e["file"])
                if spec.get("chiave", "prima") in e and os.path.exists(f):
                    archivio[impronta(pagine_da_file(f)[0])] = e[spec.get("chiave", "prima")]
        else:
            dati = contenuto[spec.get("chiave", "prima")]
    return LettoreFinto(dati, spec.get("nome", "finto"), archivio)
