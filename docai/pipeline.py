"""Flusso completo per un documento: lettura -> verifica -> seconda opinione sui gialli -> risultato.

Seconda opinione (cascata): se ci sono campi gialli e nella configurazione c'e' un secondo modello.
Due modi (in configurazione: `seconda_opinione_modo: mirata | completa`, predefinito mirata):
  - mirata:   il secondo modello guarda il documento ma risponde SOLO sui campi gialli (domanda breve, risposta
              di poche parole): costa circa la meta' e si concentra sui punti difficili;
  - completa: il secondo modello rilegge tutto il documento (puo' trovare anche righe mancanti).
Per ogni campo giallo:
  - se il secondo modello legge lo stesso valore            -> verde ("confermato da due modelli")
  - se il secondo trova un codice valido nel catalogo        -> si prende quello, verde
  - altrimenti resta giallo e il valore del secondo modello diventa un'alternativa proposta all'operatore.
"""
from __future__ import annotations

from . import lettori, verifica as V
from .config import Config
from .prompt import costruisci


class Motore:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.prompt = costruisci(cfg)
        self.cataloghi = {n: V.Catalogo(v) for n, v in cfg.cataloghi.items()}
        self._cliente = dict(self.cataloghi)
        base = __import__("os").path.dirname(__import__("os").path.abspath(cfg.percorso))
        spec = lambda k: dict(cfg.modelli[k], _base=base) if cfg.modelli.get(k) else None
        self.lettore = lettori.crea(spec("lettore"))
        self.secondo = lettori.crea(spec("seconda_opinione"))

    def impara(self, confermati: list[dict]):
        """Aggiorna il catalogo imparato dai documenti confermati (si chiama prima di leggere)."""
        self.cataloghi = dict(self._cliente, **V.impara(confermati, self.cfg))

    def elabora(self, immagini, lettore=None, secondo=None) -> dict:
        lettore, secondo = lettore or self.lettore, secondo if secondo is not None else self.secondo
        l1 = lettore.leggi(immagini, self.prompt)
        letture = [_info(l1)]
        if l1.errore and not l1.dati:
            ris = V.verifica({}, self.cfg, self.cataloghi)
            for _, c in V.celle(ris):
                c.update(stato=V.ROSSO, motivo="lettura fallita: " + l1.errore)
            return {"risultato": ris, "letture": letture, "costo": l1.costo}
        ris = V.verifica(l1.dati, self.cfg, self.cataloghi)
        costo = l1.costo
        if secondo and V.conta(ris)[V.GIALLO]:
            if self.cfg.dati.get("seconda_opinione_modo", "mirata") == "completa":
                l2 = secondo.leggi(immagini, self.prompt)
                if l2.dati:
                    self._confronta(ris, V.verifica(l2.dati, self.cfg, self.cataloghi, seconda=True))
            else:
                l2 = self._seconda_mirata(ris, immagini, secondo)
            letture.append(_info(l2))
            costo += l2.costo
        for _, c in V.celle(ris):  # colore del semaforo alla lettura: resta anche dopo la conferma
            c["colore_lettura"] = c["stato"]
        return {"risultato": ris, "letture": letture, "costo": costo}

    # ------------------------------------------------------------------ seconda opinione mirata
    def _spec(self, percorso):
        if percorso[0] == "campi":
            return next(c for c in self.cfg.campi if c["nome"] == percorso[1])
        return next(c for c in self.cfg.tabella["colonne"] if c["nome"] == percorso[2])

    def _domanda(self, ris: dict) -> tuple[str, dict]:
        gialli, righe = {}, []
        for p, c in V.celle(ris):
            if c["stato"] != V.GIALLO:
                continue
            spec = self._spec(p)
            # la lettura del primo modello NON viene mostrata: il secondo deve leggere "alla cieca",
            # altrimenti tende a ripetere lo stesso valore (e due errori uguali diventerebbero verdi)
            if p[0] == "campi":
                k = p[1]
                righe.append(f'- "{k}": campo "{spec.get("etichetta", k)}"')
            else:
                k = f"{self.cfg.tabella['nome']}[{p[1]}].{p[2]}"
                contesto = ", ".join(f"{n}={v['valore']}" for n, v in ris["righe"][p[1]].items() if n != p[2] and v["valore"])
                righe.append(f'- "{k}": riga {p[1] + 1} della tabella ({contesto}), colonna "{spec.get("etichetta", p[2])}"')
            gialli[k] = p
        d = self.cfg.dati
        testo = (f"Documento: {d.get('documento', 'documento')}. Alcuni campi scritti a mano sono difficili da leggere.\n"
                 "Guarda con attenzione le immagini e trascrivi carattere per carattere cosa c'e' scritto in questi campi "
                 "(trascrivi, non correggere e non indovinare; se il campo e' vuoto usa null):\n" + "\n".join(righe) +
                 "\nRegole del modulo:\n" + "\n".join(f"- {r}" for r in self.cfg.regole) +
                 "\nRispondi solo con JSON: {" + ", ".join(f'"{k}": "..."' for k in gialli) + "}")
        return testo, gialli

    def _seconda_mirata(self, ris: dict, immagini, secondo):
        testo, gialli = self._domanda(ris)
        l2 = secondo.leggi(immagini, testo, focus="Rispondi solo con il JSON richiesto.")
        for k, p in gialli.items():
            if k in l2.dati:
                v = l2.dati[k]
            else:  # lettori che restituiscono il documento intero (es. demo): si prende il campo dal documento
                try:
                    v = l2.dati[p[1]] if p[0] == "campi" else l2.dati[self.cfg.tabella["nome"]][p[1]][p[2]]
                except (KeyError, IndexError, TypeError):
                    continue
            c = ris["campi"][p[1]] if p[0] == "campi" else ris["righe"][p[1]][p[2]]
            self._decidi(c, V.valuta_valore(v, self._spec(p), self.cfg, False, self.cataloghi, seconda=True))
        return l2

    @staticmethod
    def _decidi(c: dict, c2: dict):
        corretto = next((m for m in c["motivo"].split("; ") if m.startswith("letto ")), "")
        if V.chiave(c2["valore"]) == V.chiave(c["valore"]) and c2["stato"] == V.VERDE:
            # stesso valore e valido (formato/catalogo): confermato
            c.update(stato=V.VERDE, motivo="confermato da due modelli" + (f" ({corretto})" if corretto else ""))
        elif c2["stato"] == V.VERDE and c2["motivo"].startswith("trovato in"):
            c.update(valore=c2["valore"], stato=V.VERDE,
                     motivo="seconda lettura " + c2["motivo"] + f" (prima lettura: {c['valore']})")
        elif V.chiave(c2["valore"]) == V.chiave(c["valore"]):
            c["motivo"] += "; il secondo modello legge uguale ma il valore non rispetta il formato"
        elif not V.vuoto(c2["valore"]):
            c["alternative"] = [c2["valore"]] + [a for a in c["alternative"] if a != c2["valore"]]
            c["motivo"] += "; il secondo modello legge diversamente"

    @staticmethod
    def _confronta(ris: dict, ris2: dict):
        def prendi(r, percorso):
            try:
                return r[percorso[0]][percorso[1]] if percorso[0] == "campi" else r["righe"][percorso[1]][percorso[2]]
            except (IndexError, KeyError):
                return None
        for percorso, c in V.celle(ris):
            if c["stato"] != V.GIALLO:
                continue
            c2 = prendi(ris2, percorso)
            if c2 is None:
                continue
            Motore._decidi(c, c2)
        # righe trovate solo dal secondo modello: aggiunte come gialle
        for i in range(len(ris["righe"]), len(ris2["righe"])):
            nuova = {}
            for n, c2 in ris2["righe"][i].items():
                nuova[n] = dict(c2, stato=V.GIALLO, motivo="riga trovata solo dal secondo modello")
            ris["righe"].append(nuova)


def _info(l) -> dict:
    return {"modello": l.modello, "secondi": round(l.secondi, 1), "token_in": l.token_in, "token_out": l.token_out,
            "costo": round(l.costo, 5), "errore": l.errore, "dati": l.dati}
