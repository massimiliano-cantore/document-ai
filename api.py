"""API del Document AI (FastAPI). Avvio:
    uvicorn api:crea_app --factory --port 8001
Configurazione con variabili d'ambiente:
    DOCAI_PROGETTO  file di progetto o configurazione (predefinito config/progetto_demo.yaml, senza chiavi API)
    DOCAI_ARCHIVIO  cartella dell'archivio (predefinito dati)
    ANTHROPIC_API_KEY  solo se la configurazione usa il lettore anthropic
Documentazione interattiva: http://localhost:8001/docs

POST /api/documenti                    carica un PDF o un'immagine: classifica, legge, verifica, archivia
GET  /api/documenti?stato=da_rivedere  elenco dei documenti (filtro facoltativo per stato)
GET  /api/documenti/{id}               risultato completo con il semaforo di ogni campo
GET  /api/documenti/{id}/pagine/{n}    immagine della pagina n (JPEG)
PUT  /api/documenti/{id}/revisione     correzioni dell'operatore ed eventuale conferma
GET  /api/statistiche                  numeri dell'archivio (documenti, % verdi, correzioni, costo)
GET  /api/esporta                      esportazione Excel (documenti, righe, registro correzioni)
GET  /api/salute                       stato del servizio
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from docai import acquisizione
from docai.archivio import Archivio
from docai.progetto import Progetto
from docai.verifica import conta

ESTENSIONI = acquisizione.ESTENSIONI_IMMAGINE | {".pdf"}
MAX_BYTE = 50 * 1024 * 1024


# ---------------------------------------------------------------------------------------------- modelli dati
class Semaforo(BaseModel):
    verde: int
    giallo: int
    rosso: int


class DocumentoCaricato(BaseModel):
    id: int | None = Field(description="id in archivio; null se saltato perche' gia' presente")
    file: str
    tipo: str | None
    etichetta: str
    classificazione: str | None = None
    semaforo: Semaforo | None = None
    costo: float = 0.0
    saltato: str | None = Field(None, description="motivo, se il documento era gia' in archivio")


class EsitoCaricamento(BaseModel):
    documenti: list[DocumentoCaricato]
    costo_totale: float


class Modifica(BaseModel):
    campo: str
    prima: Any = None
    dopo: Any = None
    colore_prima: str | None = None


class Revisione(BaseModel):
    risultato: dict = Field(description="risultato corretto, stessa struttura di GET /api/documenti/{id}")
    modifiche: list[Modifica] = []
    utente: str = Field(min_length=1, max_length=100)
    conferma: bool = False


# ---------------------------------------------------------------------------------------------- applicazione
def crea_app(progetto: str | None = None, archivio: str | None = None) -> FastAPI:
    percorso_progetto = progetto or os.getenv("DOCAI_PROGETTO", "config/progetto_demo.yaml")
    cartella_archivio = archivio or os.getenv("DOCAI_ARCHIVIO", "dati")
    blocco = threading.Lock()   # SQLite e i motori non sono pensati per elaborazioni in parallelo

    @asynccontextmanager
    async def ciclo_vita(app: FastAPI):
        app.state.prog = await run_in_threadpool(Progetto, percorso_progetto)
        app.state.arch = Archivio(cartella_archivio)
        yield
        app.state.arch.db.close()

    app = FastAPI(title="Document AI - lettura documenti", version="1.0", lifespan=ciclo_vita,
                  description="Lettura di moduli scritti a mano e stampati con semaforo di affidabilita' per campo.")

    def documento_o_404(did: int) -> dict:
        try:
            return app.state.arch.documento(did)
        except TypeError:   # fetchone() ha restituito None
            raise HTTPException(404, f"documento {did} non trovato")

    def _elabora(percorso: str, nome: str, tipo, inizio, max_pagine, rileggi) -> EsitoCaricamento:
        prog, arch = app.state.prog, app.state.arch
        with blocco:
            imp = hashlib.sha1(Path(percorso).read_bytes()).hexdigest()
            gia = None if rileggi else (arch.gia_presente(imp) or arch.stesso_nome(nome))
            if gia:
                return EsitoCaricamento(documenti=[DocumentoCaricato(
                    id=None, file=nome, tipo=None, etichetta="", saltato=f"file gia' in archivio (documento {gia})")],
                    costo_totale=0.0)
            pagine = acquisizione.pagine_da_file(percorso)
            gruppi = acquisizione.raggruppa(pagine, inizio, max_pagine)
            if not gruppi:
                raise ValueError("nessun documento trovato: le pagine sembrano bianche")
            prog.impara(arch)
            out, spesa = [], 0.0
            for j, doc in enumerate(gruppi, 1):
                n = nome if j == 1 else f"{nome}#{j}"
                simile = None if rileggi else arch.stesso_documento(doc[0])
                if simile:
                    out.append(DocumentoCaricato(id=None, file=n, tipo=None, etichetta="",
                                                 saltato=f"stesso documento gia' in archivio (documento {simile})"))
                    continue
                esito = prog.elabora(doc, nome, tipo)
                did = arch.aggiungi(n, doc, esito, f"{imp}#{j}")
                k = conta(esito["risultato"])
                spesa += esito["costo"]
                out.append(DocumentoCaricato(id=did, file=n, tipo=esito["tipo"], etichetta=prog.etichetta(esito["tipo"]),
                                             classificazione=esito.get("classificazione"), semaforo=Semaforo(**k),
                                             costo=round(esito["costo"], 5)))
            return EsitoCaricamento(documenti=out, costo_totale=round(spesa, 5))

    # ------------------------------------------------------------------------------------------ endpoint
    @app.get("/api/salute")
    def salute():
        prog = app.state.prog
        return {"stato": "ok", "versione_api": app.version, "cliente": prog.cliente,
                "tipi": {t: prog.etichetta(t) for t in prog.tipi}, "progetto": percorso_progetto}

    @app.post("/api/documenti", response_model=EsitoCaricamento)
    async def carica(file: UploadFile = File(..., description="PDF o immagine (jpg, png, tif...)"),
                     tipo: str | None = Form(None, description="forza il tipo di documento (salta il riconoscimento)"),
                     inizio: str | None = Form(None, description="parole di inizio documento separate da virgola"),
                     max_pagine: int = Form(2, ge=1, le=20),
                     rileggi: bool = Form(False, description="rilegge anche se gia' in archivio (si paga di nuovo)")):
        nome = Path(file.filename or "documento").name
        est = Path(nome).suffix.lower()
        if est not in ESTENSIONI:
            raise HTTPException(415, f"formato {est or '?'} non supportato: usare {', '.join(sorted(ESTENSIONI))}")
        if tipo and tipo not in app.state.prog.tipi:
            raise HTTPException(422, f"tipo '{tipo}' sconosciuto: {', '.join(app.state.prog.tipi)}")
        dati = await file.read()
        if not dati:
            raise HTTPException(422, "file vuoto")
        if len(dati) > MAX_BYTE:
            raise HTTPException(413, "file troppo grande (max 50 MB)")
        parole = [p.strip() for p in inizio.split(",") if p.strip()] if inizio else None
        with tempfile.TemporaryDirectory() as tmp:
            percorso = os.path.join(tmp, nome)
            Path(percorso).write_bytes(dati)
            try:
                return await run_in_threadpool(_elabora, percorso, nome, tipo, parole, max_pagine, rileggi)
            except ValueError as e:
                raise HTTPException(422, str(e))

    @app.get("/api/documenti")
    def elenco(stato: Literal["da_rivedere", "confermato", "da_classificare"] | None = None):
        return app.state.arch.elenco(stato).to_dict(orient="records")

    @app.get("/api/documenti/{did}")
    def documento(did: int):
        d = documento_o_404(did)
        d["etichetta"] = app.state.prog.etichetta(d["tipo"])
        d["semaforo"] = conta(d["risultato"])
        return d

    @app.get("/api/documenti/{did}/pagine/{n}")
    def pagina(did: int, n: int):
        d = documento_o_404(did)
        if not 1 <= n <= d["pagine"]:
            raise HTTPException(404, f"il documento {did} ha {d['pagine']} pagine")
        return FileResponse(app.state.arch.pagina(did, n), media_type="image/jpeg")

    @app.put("/api/documenti/{did}/revisione")
    def revisione(did: int, r: Revisione):
        documento_o_404(did)
        if not isinstance(r.risultato.get("campi"), dict) or not isinstance(r.risultato.get("righe"), list):
            raise HTTPException(422, "risultato deve contenere 'campi' (oggetto) e 'righe' (lista)")
        try:
            k = conta(r.risultato)
        except (KeyError, TypeError, AttributeError):
            raise HTTPException(422, "ogni campo deve avere 'stato' tra verde, giallo, rosso")
        if r.conferma and (k["giallo"] or k["rosso"]):
            raise HTTPException(409, f"non si puo' confermare: restano {k['giallo']} gialli e {k['rosso']} rossi")
        mod = [(m.campo, m.prima, m.dopo, m.colore_prima) for m in r.modifiche]
        with blocco:
            app.state.arch.salva_revisione(did, r.risultato, mod, r.utente, r.conferma)
        return {"id": did, "stato": "confermato" if r.conferma else "da_rivedere", "semaforo": k}

    @app.get("/api/statistiche")
    def statistiche():
        return app.state.arch.statistiche()

    @app.get("/api/esporta")
    def esporta(solo_confermati: bool = Query(False)):
        prog = app.state.prog
        dest = os.path.join(tempfile.mkdtemp(), "documenti.xlsx")
        with blocco:
            percorso = app.state.arch.esporta(dest, solo_confermati, {t: prog.etichetta(t) for t in prog.tipi})
        return FileResponse(percorso, filename=os.path.basename(percorso))

    return app
