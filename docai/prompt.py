"""Costruzione del prompt a partire dalla configurazione del cliente."""
from __future__ import annotations

import json

from .config import Config


def schema(cfg: Config) -> dict:
    s = {c["nome"]: f"<{c.get('etichetta', c['nome'])}> o null" for c in cfg.campi}
    if cfg.tabella:
        s[cfg.tabella["nome"]] = [{c["nome"]: f"<{c.get('etichetta', c['nome'])}>" for c in cfg.tabella["colonne"]}]
    s["campi_incerti"] = ["nomi dei campi letti con poca sicurezza, es. seriale, righe[1].codice"]
    return s


def costruisci(cfg: Config) -> str:
    d = cfg.dati
    righe = [
        f"Sei un sistema di estrazione dati da documenti scansionati: {d.get('documento', 'documento')}.",
        (d.get("descrizione_documento") or "").strip(),
        "Molti campi possono essere scritti a mano, anche in modo poco leggibile.",
        "",
        "Restituisci SOLO un oggetto JSON con questa struttura:",
        json.dumps(schema(cfg), ensure_ascii=False, indent=1),
        "",
        "Regole:",
    ]
    righe += [f"- {r}" for r in cfg.regole]
    righe += ["- Se un campo non e' presente o e' vuoto usa null.", "Rispondi solo con il JSON."]
    return "\n".join(righe)
