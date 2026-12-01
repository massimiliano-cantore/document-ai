"""Archivio locale (SQLite + immagini su disco): documenti, letture, correzioni, esportazione."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3

import pandas as pd
from PIL import Image

from . import verifica as V
from .lettori import impronta as impronta_visiva

SOGLIA_STESSO_DOCUMENTO = 30   # bit diversi (su 816) sotto cui due pagine sono lo stesso documento

SCHEMA = """
CREATE TABLE IF NOT EXISTS documenti (
  id INTEGER PRIMARY KEY AUTOINCREMENT, file TEXT, pagine INTEGER, creato TEXT,
  stato TEXT,            -- da_classificare | da_rivedere | confermato
  tipo TEXT, classificazione TEXT, impronta TEXT,
  verdi INTEGER, gialli INTEGER, rossi INTEGER, costo REAL,
  risultato TEXT, letture TEXT, confermato_da TEXT, confermato_il TEXT);
CREATE TABLE IF NOT EXISTS correzioni (
  id INTEGER PRIMARY KEY AUTOINCREMENT, documento INTEGER, campo TEXT, prima TEXT, dopo TEXT, utente TEXT, quando TEXT);
"""


class Archivio:
    def __init__(self, cartella: str):
        self.cartella = cartella
        os.makedirs(os.path.join(cartella, "pagine"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(cartella, "archivio.db"), check_same_thread=False)
        self.db.executescript(SCHEMA)
        colonne = {r[1] for r in self.db.execute("PRAGMA table_info(documenti)")}
        for c in ("tipo", "classificazione", "impronta", "impronta_visiva"):  # archivi creati con la versione precedente
            if c not in colonne:
                self.db.execute(f"ALTER TABLE documenti ADD COLUMN {c} TEXT")
        # documenti gia' in archivio senza impronta visiva: si calcola dalla prima pagina salvata
        for (did,) in self.db.execute("SELECT id FROM documenti WHERE impronta_visiva IS NULL").fetchall():
            try:
                self.db.execute("UPDATE documenti SET impronta_visiva=? WHERE id=?",
                                (str(impronta_visiva(Image.open(self.pagina(did, 1)))), did))
            except OSError:
                pass
        if "colore_prima" not in {r[1] for r in self.db.execute("PRAGMA table_info(correzioni)")}:
            self.db.execute("ALTER TABLE correzioni ADD COLUMN colore_prima TEXT")
        self.db.commit()

    def confermati(self, tipo: str) -> list[dict]:
        """Risultati dei documenti confermati di un tipo (per il catalogo imparato)."""
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT risultato FROM documenti WHERE stato='confermato' AND tipo IS ?", (tipo,))]

    @staticmethod
    def _stato(esito: dict, k: dict) -> str:
        if esito.get("tipo") is None and "tipo" in esito:
            return "da_classificare"
        return "da_rivedere" if k[V.GIALLO] or k[V.ROSSO] else "confermato"

    def gia_presente(self, impronta: str) -> int | None:
        """Stesso file (stessi byte) gia' caricato."""
        r = self.db.execute("SELECT id FROM documenti WHERE impronta=? OR impronta LIKE ?", (impronta, impronta + "#%")).fetchone()
        return r[0] if r else None

    def stesso_nome(self, nome: str) -> int | None:
        r = self.db.execute("SELECT id FROM documenti WHERE file=? OR file LIKE ?", (nome, nome + "#%")).fetchone()
        return r[0] if r else None

    def stesso_documento(self, prima_pagina: Image.Image) -> int | None:
        """Stesso documento anche se riscansionato, salvato con altro nome o in altro formato."""
        k = impronta_visiva(prima_pagina)
        for did, v in self.db.execute("SELECT id, impronta_visiva FROM documenti WHERE impronta_visiva IS NOT NULL"):
            if bin(k ^ int(v)).count("1") <= SOGLIA_STESSO_DOCUMENTO:
                return did
        return None

    def elimina(self, did: int):
        n = self.db.execute("SELECT pagine FROM documenti WHERE id=?", (did,)).fetchone()
        for i in range(1, (n[0] if n else 0) + 1):
            try:
                os.remove(self.pagina(did, i))
            except OSError:
                pass
        self.db.execute("DELETE FROM documenti WHERE id=?", (did,))
        self.db.execute("DELETE FROM correzioni WHERE documento=?", (did,))
        self.db.commit()

    def aggiungi(self, file: str, immagini: list[Image.Image], esito: dict, impronta: str | None = None) -> int:
        k = V.conta(esito["risultato"])
        cur = self.db.execute(
            "INSERT INTO documenti (file,pagine,creato,stato,tipo,classificazione,verdi,gialli,rossi,costo,risultato,letture,impronta,"
            "impronta_visiva) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (file, len(immagini), dt.datetime.now().isoformat(timespec="seconds"), self._stato(esito, k),
             esito.get("tipo"), esito.get("classificazione"), k[V.VERDE], k[V.GIALLO], k[V.ROSSO],
             esito.get("costo", 0), json.dumps(esito["risultato"], ensure_ascii=False),
             json.dumps(esito["letture"], ensure_ascii=False), impronta,
             str(impronta_visiva(immagini[0])) if immagini else None))
        did = cur.lastrowid
        for i, img in enumerate(immagini, 1):
            img.save(self.pagina(did, i), "JPEG", quality=85)
        self.db.commit()
        return did

    def immagini(self, did: int) -> list[Image.Image]:
        n = self.db.execute("SELECT pagine FROM documenti WHERE id=?", (did,)).fetchone()[0]
        return [Image.open(self.pagina(did, i)).convert("RGB") for i in range(1, n + 1)]

    def rileggi(self, did: int, esito: dict, utente: str):
        """Sostituisce la lettura (es. dopo che l'operatore ha scelto il tipo giusto)."""
        k = V.conta(esito["risultato"])
        vecchio = self.db.execute("SELECT tipo, costo FROM documenti WHERE id=?", (did,)).fetchone()
        self.db.execute("UPDATE documenti SET tipo=?, classificazione=?, stato=?, verdi=?, gialli=?, rossi=?, costo=?,"
                        " risultato=?, letture=? WHERE id=?",
                        (esito.get("tipo"), esito.get("classificazione"), self._stato(esito, k), k[V.VERDE], k[V.GIALLO],
                         k[V.ROSSO], (vecchio[1] or 0) + esito.get("costo", 0), json.dumps(esito["risultato"], ensure_ascii=False),
                         json.dumps(esito["letture"], ensure_ascii=False), did))
        self.db.execute("INSERT INTO correzioni (documento,campo,prima,dopo,utente,quando) VALUES (?,?,?,?,?,?)",
                        (did, "tipo documento", str(vecchio[0]), str(esito.get("tipo")), utente,
                         dt.datetime.now().isoformat(timespec="seconds")))
        self.db.commit()

    def pagina(self, did: int, n: int) -> str:
        return os.path.join(self.cartella, "pagine", f"doc{did:06d}_p{n}.jpg")

    def elenco(self, stato: str | None = None) -> pd.DataFrame:
        q = "SELECT id,file,tipo,pagine,creato,stato,verdi,gialli,rossi,costo FROM documenti"
        return pd.read_sql_query(q + (" WHERE stato=?" if stato else "") + " ORDER BY id", self.db,
                                 params=(stato,) if stato else ())

    def documento(self, did: int) -> dict:
        r = self.db.execute("SELECT file,pagine,stato,risultato,letture,tipo,classificazione FROM documenti WHERE id=?", (did,)).fetchone()
        return {"id": did, "file": r[0], "pagine": r[1], "stato": r[2], "risultato": json.loads(r[3]), "letture": json.loads(r[4]),
                "tipo": r[5], "classificazione": r[6]}

    def salva_revisione(self, did: int, risultato: dict, modifiche: list[tuple], utente: str, conferma: bool):
        ora = dt.datetime.now().isoformat(timespec="seconds")
        for m in modifiche:  # (campo, prima, dopo[, colore che il campo aveva prima della correzione])
            campo, prima, dopo = m[:3]
            self.db.execute("INSERT INTO correzioni (documento,campo,prima,dopo,utente,quando,colore_prima) VALUES (?,?,?,?,?,?,?)",
                            (did, campo, str(prima), str(dopo), utente, ora, m[3] if len(m) > 3 else None))
        k = V.conta(risultato)
        self.db.execute("UPDATE documenti SET risultato=?, verdi=?, gialli=?, rossi=?, stato=?, confermato_da=?, confermato_il=? WHERE id=?",
                        (json.dumps(risultato, ensure_ascii=False), k[V.VERDE], k[V.GIALLO], k[V.ROSSO],
                         "confermato" if conferma else "da_rivedere", utente if conferma else None, ora if conferma else None, did))
        self.db.commit()

    def esporta(self, percorso: str, solo_confermati: bool = False, etichette: dict | None = None) -> str:
        """Un foglio 'documenti' e uno 'righe' per ogni tipo di documento, piu' il registro delle correzioni."""
        fogli = {}
        q = "SELECT id,file,stato,tipo,risultato FROM documenti" + (" WHERE stato='confermato'" if solo_confermati else "")
        for did, file, stato, tipo, ris in self.db.execute(q):
            r = json.loads(ris)
            nome = (etichette or {}).get(tipo, tipo or "da classificare")
            fogli.setdefault(nome, ([], []))
            fogli[nome][0].append({"documento": did, "file": file, "stato": stato,
                                   **{n: c["valore"] for n, c in r["campi"].items()},
                                   "campi_gialli": ", ".join(n for n, c in r["campi"].items() if c["stato"] != V.VERDE)})
            for i, rr in enumerate(r["righe"], 1):
                fogli[nome][1].append({"documento": did, "riga": i, **{n: c["valore"] for n, c in rr.items()},
                                       "da_controllare": ", ".join(n for n, c in rr.items() if c["stato"] != V.VERDE)})
        if percorso.endswith(".csv"):
            base = percorso[:-4]
            for nome, (campi, righe) in fogli.items():
                suff = "" if len(fogli) == 1 else "_" + "".join(ch if ch.isalnum() else "_" for ch in nome)
                pd.DataFrame(campi).to_csv(base + suff + ".csv", index=False)
                if righe:
                    pd.DataFrame(righe).to_csv(base + suff + "_righe.csv", index=False)
        else:
            with pd.ExcelWriter(percorso) as w:
                if not fogli:
                    pd.DataFrame().to_excel(w, sheet_name="Documenti", index=False)
                for nome, (campi, righe) in fogli.items():
                    corto = "".join(ch for ch in nome if ch not in "[]:*?/\\")[:22]
                    pd.DataFrame(campi).to_excel(w, sheet_name=corto if len(fogli) > 1 else "Documenti", index=False)
                    if righe:
                        pd.DataFrame(righe).to_excel(w, sheet_name=(corto + " righe") if len(fogli) > 1 else "Righe", index=False)
                pd.read_sql_query("SELECT * FROM correzioni", self.db).to_excel(w, sheet_name="Correzioni", index=False)
        return percorso

    def esporta_json(self, cartella: str) -> int:
        """Un file JSON per ogni documento confermato: il formato letto dalla knowledge base (kb-riparazioni).
        Per ogni valore: colore del semaforo alla lettura e origine (letto | corretto). Restituisce quanti file."""
        os.makedirs(cartella, exist_ok=True)
        q = "SELECT id,file,pagine,tipo,risultato,confermato_da,confermato_il FROM documenti WHERE stato='confermato'"
        n = 0
        for did, file, pagine, tipo, ris, da, il_ in self.db.execute(q).fetchall():
            r = json.loads(ris)

            def cella(c):
                return {"valore": c.get("valore"), "colore_lettura": c.get("colore_lettura"),
                        "origine": "corretto" if str(c.get("motivo", "")).startswith("corretto da") else "letto"}
            stem = os.path.splitext(os.path.basename(file.split("#")[0]))[0] + (f"_{file.split('#')[1]}" if "#" in file else "")
            dati = {"formato": "docai-scheda/1", "id": f"{did:05d}_{stem}", "file_origine": os.path.basename(file),
                    "tipo": tipo, "confermato_da": da or "automatico", "confermato_il": il_,
                    "immagini": [os.path.relpath(self.pagina(did, k), self.cartella).replace(os.sep, "/") for k in range(1, (pagine or 0) + 1)],
                    "campi": {k: cella(c) for k, c in r["campi"].items()},
                    "righe": [{k: cella(c) for k, c in rr.items()} for rr in r.get("righe", [])]}
            with open(os.path.join(cartella, dati["id"] + ".json"), "w", encoding="utf-8") as f:
                json.dump(dati, f, ensure_ascii=False, indent=2)
            n += 1
        return n

    def statistiche(self) -> dict:
        d = self.elenco()
        cor = self.db.execute("SELECT COUNT(*) FROM correzioni").fetchone()[0]
        tot = int((d.verdi + d.gialli + d.rossi).sum()) if len(d) else 0
        return {"documenti": len(d), "confermati": int((d.stato == "confermato").sum()) if len(d) else 0,
                "da_classificare": int((d.stato == "da_classificare").sum()) if len(d) else 0,
                "campi": tot, "verdi_%": round(float(100 * d.verdi.sum() / tot), 1) if tot else 0,
                "correzioni": cor, "costo_totale_$": round(float(d.costo.sum()), 3) if len(d) else 0}
