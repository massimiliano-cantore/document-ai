"""API del Document AI (FastAPI). Avvio:
    uvicorn api:crea_app --factory --port 8001
Configurazione con variabili d'ambiente:
    DOCAI_PROGETTO  file di progetto o configurazione (predefinito config/progetto_demo.yaml, senza chiavi API)
    DOCAI_ARCHIVIO  cartella dell'archivio (predefinito dati)
    DOCAI_CHIAVI    chiavi API ammesse, separate da virgola. Se impostata, ogni chiamata deve avere
                    l'intestazione  X-API-Key: <chiave>  (tranne /api/salute). Se vuota, l'API e' aperta (solo demo).
    ANTHROPIC_API_KEY  solo se la configurazione usa il lettore anthropic
Documentazione interattiva: http://localhost:8001/docs

POST /api/documenti                    carica un PDF o un'immagine e aspetta la lettura (documenti singoli, demo)
POST /api/lavori                       come sopra ma risponde subito con l'id del lavoro (per i gestionali)
GET  /api/lavori/{id}                  stato del lavoro: in_coda, in_corso, completato (con l'esito), errore
GET  /api/documenti?stato=da_rivedere  elenco dei documenti (filtro facoltativo per stato)
GET  /api/documenti/{id}               risultato completo con il semaforo di ogni campo
GET  /api/documenti/{id}/pagine/{n}    immagine della pagina n (JPEG)
PUT  /api/documenti/{id}/revisione     correzioni dell'operatore ed eventuale conferma
GET  /api/statistiche                  numeri dell'archivio (documenti, % verdi, correzioni, costo)
GET  /api/esporta                      esportazione Excel (documenti, righe, registro correzioni)
GET  /api/salute                       stato del servizio
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
import secrets
import shutil
import tempfile
import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Security, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from docai import acquisizione
from docai.archivio import Archivio
from docai.progetto import Progetto
from docai.verifica import conta

ESTENSIONI = acquisizione.ESTENSIONI_IMMAGINE | {".pdf"}
MAX_BYTE = 50 * 1024 * 1024
MAX_LAVORI = 1000          # lavori ricordati in memoria (i documenti restano comunque in archivio)
APERTI = {"/api/salute", "/docs", "/openapi.json", "/docs/oauth2-redirect", "/redoc"}
log = logging.getLogger("docai.api")
SCHEMA_CHIAVE = APIKeyHeader(name="X-API-Key", auto_error=False, description="chiave in DOCAI_CHIAVI")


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


class Lavoro(BaseModel):
    lavoro: str
    stato: Literal["in_coda", "in_corso", "completato", "errore"]
    file: str
    creato: str
    finito: str | None = None
    esito: EsitoCaricamento | None = None
    errore: str | None = None


class Revisione(BaseModel):
    risultato: dict = Field(description="risultato corretto, stessa struttura di GET /api/documenti/{id}")
    modifiche: list[Modifica] = []
    utente: str = Field(min_length=1, max_length=100)
    conferma: bool = False


# ---------------------------------------------------------------------------------------------- applicazione
def crea_app(progetto: str | None = None, archivio: str | None = None, chiavi: list[str] | None = None) -> FastAPI:
    percorso_progetto = progetto or os.getenv("DOCAI_PROGETTO", "config/progetto_demo.yaml")
    cartella_archivio = archivio or os.getenv("DOCAI_ARCHIVIO", "dati")
    ammesse = [c.strip() for c in (chiavi if chiavi is not None else os.getenv("DOCAI_CHIAVI", "").split(",")) if c.strip()]
    blocco = threading.Lock()   # SQLite e i motori non sono pensati per elaborazioni in parallelo
    lavori: OrderedDict[str, dict] = OrderedDict()
    coda = ThreadPoolExecutor(max_workers=1, thread_name_prefix="docai-lavori")   # un documento alla volta
    cartella_lavori = tempfile.mkdtemp(prefix="docai_lavori_")

    @asynccontextmanager
    async def ciclo_vita(app: FastAPI):
        if not ammesse:
            log.warning("DOCAI_CHIAVI non impostata: API senza autenticazione (va bene solo per la demo)")
        app.state.prog = await run_in_threadpool(Progetto, percorso_progetto)
        app.state.arch = Archivio(cartella_archivio)
        yield
        coda.shutdown(wait=True, cancel_futures=True)
        shutil.rmtree(cartella_lavori, ignore_errors=True)
        app.state.arch.db.close()

    def controlla_chiave(request: Request, chiave: str | None = Security(SCHEMA_CHIAVE)):
        if not ammesse or request.url.path in APERTI:
            return
        data = chiave or ""
        if not any(secrets.compare_digest(data.encode(), c.encode()) for c in ammesse):
            raise HTTPException(401, "chiave API mancante o non valida (intestazione X-API-Key)",
                                headers={"WWW-Authenticate": "ApiKey"})

    app = FastAPI(title="Document AI - lettura documenti", version="1.1", lifespan=ciclo_vita,
                  dependencies=[Depends(controlla_chiave)],
                  description="Lettura di moduli scritti a mano e stampati con semaforo di affidabilita' per campo. "
                              "Autenticazione: intestazione X-API-Key.")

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

    async def ricevi(file: UploadFile, tipo: str | None, inizio: str | None) -> tuple[str, bytes, list[str] | None]:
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
        return nome, dati, parole

    def _esegui_lavoro(lid: str, percorso: str, nome: str, tipo, parole, max_pagine, rileggi):
        lav = lavori[lid]
        lav["stato"] = "in_corso"
        try:
            lav["esito"] = _elabora(percorso, nome, tipo, parole, max_pagine, rileggi)
            lav["stato"] = "completato"
        except Exception as e:   # il lavoro non deve far cadere il servizio: l'errore resta nel lavoro
            log.exception("lavoro %s fallito", lid)
            lav.update(stato="errore", errore=str(e)[:500])
        finally:
            lav["finito"] = dt.datetime.now().isoformat(timespec="seconds")
            shutil.rmtree(os.path.dirname(percorso), ignore_errors=True)

    @app.post("/api/lavori", response_model=Lavoro, status_code=202)
    async def nuovo_lavoro(file: UploadFile = File(..., description="PDF o immagine (jpg, png, tif...)"),
                           tipo: str | None = Form(None, description="forza il tipo di documento"),
                           inizio: str | None = Form(None, description="parole di inizio documento separate da virgola"),
                           max_pagine: int = Form(2, ge=1, le=20),
                           rileggi: bool = Form(False, description="rilegge anche se gia' in archivio")):
        """Mette il documento in coda e risponde subito. Lo stato si controlla con GET /api/lavori/{id}."""
        nome, dati, parole = await ricevi(file, tipo, inizio)
        lid = uuid.uuid4().hex
        cartella = os.path.join(cartella_lavori, lid)
        os.makedirs(cartella)
        percorso = os.path.join(cartella, nome)
        Path(percorso).write_bytes(dati)
        lavori[lid] = {"lavoro": lid, "stato": "in_coda", "file": nome,
                       "creato": dt.datetime.now().isoformat(timespec="seconds")}
        while len(lavori) > MAX_LAVORI:   # si dimenticano i lavori piu' vecchi gia' finiti
            vecchio = next((k for k, v in lavori.items() if v["stato"] in ("completato", "errore")), None)
            if vecchio is None:
                break
            lavori.pop(vecchio)
        coda.submit(_esegui_lavoro, lid, percorso, nome, tipo, parole, max_pagine, rileggi)
        return lavori[lid]

    @app.get("/api/lavori/{lid}", response_model=Lavoro)
    def stato_lavoro(lid: str):
        if lid not in lavori:
            raise HTTPException(404, f"lavoro {lid} non trovato (i lavori si perdono al riavvio del servizio)")
        return lavori[lid]

    @app.post("/api/documenti", response_model=EsitoCaricamento)
    async def carica(file: UploadFile = File(..., description="PDF o immagine (jpg, png, tif...)"),
                     tipo: str | None = Form(None, description="forza il tipo di documento (salta il riconoscimento)"),
                     inizio: str | None = Form(None, description="parole di inizio documento separate da virgola"),
                     max_pagine: int = Form(2, ge=1, le=20),
                     rileggi: bool = Form(False, description="rilegge anche se gia' in archivio (si paga di nuovo)")):
        """Legge subito e aspetta il risultato. Per i gestionali e i documenti lunghi usare POST /api/lavori."""
        nome, dati, parole = await ricevi(file, tipo, inizio)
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
