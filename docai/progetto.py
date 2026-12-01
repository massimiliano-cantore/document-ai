"""Progetto di un cliente: uno o piu' tipi di documento, ognuno con la sua configurazione.

File di progetto (YAML):
    cliente: "Nome cliente"
    tipi:
      scheda_riparazione: scheda.yaml
      ddt: ddt.yaml
    classificatore: {tipo: anthropic, modello: claude-haiku-4-5-20251001}
    per_nome_file: {ddt: ddt, scheda: scheda_riparazione}     # facoltativo
Per compatibilita' si puo' passare direttamente la configurazione di un solo tipo: diventa un progetto con un tipo.
"""
from __future__ import annotations

import os

import yaml

from . import config
from .classifica import Classificatore
from .pipeline import Motore


class Progetto:
    def __init__(self, percorso: str):
        with open(percorso, encoding="utf-8") as f:
            d = yaml.safe_load(f)
        base = os.path.dirname(os.path.abspath(percorso))
        if "tipi" in d:
            self.cliente = d.get("cliente", "")
            self.tipi = {n: config.carica(p if os.path.isabs(p) else os.path.join(base, p)) for n, p in d["tipi"].items()}
            spec = dict(d.get("classificatore") or {})
            spec["per_nome_file"] = d.get("per_nome_file") or {}
        else:  # una sola configurazione
            nome = d.get("tipo") or "documento"
            self.cliente = d.get("cliente", "")
            self.tipi = {nome: config.carica(percorso)}
            spec = {}
        self.classificatore = Classificatore(self.tipi, spec)
        self._motori = {}

    def motore(self, tipo: str) -> Motore:
        if tipo not in self._motori:
            self._motori[tipo] = Motore(self.tipi[tipo])
        return self._motori[tipo]

    def impara(self, archivio):
        """Catalogo imparato per ogni tipo, dai documenti gia' confermati nell'archivio."""
        for t in self.tipi:
            self.motore(t).impara(archivio.confermati(t))

    def etichetta(self, tipo: str | None) -> str:
        return self.tipi[tipo].dati.get("documento", tipo) if tipo in self.tipi else "da classificare"

    def elabora(self, immagini, nome_file: str = "", tipo: str | None = None) -> dict:
        """Classifica (se il tipo non e' dato) e legge. Restituisce l'esito con 'tipo' e 'classificazione'."""
        costo_cl, come = 0.0, "scelto dall'operatore"
        if tipo is None:
            tipo, come, costo_cl = self.classificatore.classifica(immagini, nome_file)
        if tipo is None:
            return {"tipo": None, "classificazione": come, "risultato": {"campi": {}, "righe": []}, "letture": [],
                    "costo": costo_cl}
        es = self.motore(tipo).elabora(immagini)
        es.update(tipo=tipo, classificazione=come, costo=es["costo"] + costo_cl)
        return es
