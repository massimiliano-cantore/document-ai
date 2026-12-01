"""Caricamento della configurazione di un cliente (file YAML) e dei suoi cataloghi."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import yaml


@dataclass
class Config:
    percorso: str
    dati: dict
    cataloghi: dict = field(default_factory=dict)

    @property
    def campi(self) -> list[dict]:
        return self.dati.get("campi") or []

    @property
    def tabella(self) -> dict | None:
        t = self.dati.get("tabella")
        return t if t and t.get("colonne") else None

    @property
    def regole(self) -> list[str]:
        return self.dati.get("regole") or []

    @property
    def modelli(self) -> dict:
        return self.dati.get("modelli") or {"lettore": {"tipo": "finto"}}

    @property
    def semaforo(self) -> dict:
        s = {"soglia_catalogo": 0.80, "stacco_catalogo": 0.08, "giallo_se_incerto": True}
        s.update(self.dati.get("semaforo") or {})
        return s

    def nomi_campi(self) -> list[str]:
        return [c["nome"] for c in self.campi]


def _leggi_elenco(p: str) -> list[str]:
    valori = []
    with open(p, encoding="utf-8") as f:
        for riga in f:
            v = riga.strip().split(";")[0].split(",")[0].strip()
            if v and not v.startswith("#"):
                valori.append(v)
    return valori


def carica(percorso: str) -> Config:
    with open(percorso, encoding="utf-8") as f:
        dati = yaml.safe_load(f)
    base = os.path.dirname(os.path.abspath(percorso))
    cataloghi = {}
    for nome, p in (dati.get("cataloghi") or {}).items():
        pp = p if os.path.isabs(p) else os.path.join(base, p)
        if os.path.exists(pp):
            cataloghi[nome] = _leggi_elenco(pp)
    return Config(percorso=percorso, dati=dati, cataloghi=cataloghi)
