# Document AI – reading handwritten business forms with LLMs

> **Product version.** The research behind it (synthetic data generator, model comparison, local fine-tuning of
> Qwen2.5-VL, accuracy measured on 100 test sheets) is in the case study
> [document-ai-schede-riparazione](https://github.com/massimiliano-cantore/document-ai-schede-riparazione).

**Turns scanned paper forms (handwritten and printed) into verified, structured data, with a per-field confidence light
so a human only checks what is actually uncertain.** Built for small and mid-sized companies that still re-type paper
forms (repair sheets, delivery notes, checklists) into their ERP by hand.

![Review screen: handwritten repair sheet on the left, automatic corrections and the one field to check on the right](docs/revisione.png)

## What it does
- **Ingestion**: PDF, photos and multi-page TIFF; several documents in one PDF are split automatically (front/back pages kept together, blank pages dropped).
- **Classification**: the document type is recognised by keywords (Tesseract OCR), file name or a cheap LLM.
- **LLM structured extraction**: a vision model reads the page and returns JSON that follows a per-client YAML schema (fields, table columns, form rules). The prompt is generated from the schema; no code changes are needed for a new form.
- **Verification**: formats, plausible dates, "ditto" marks, and fuzzy matching against the client's catalogues with typical handwriting confusions (O/0, S/5, I/1...).
- **Second opinion (model cascade)**: only uncertain fields are re-read "blind" by a second model; agreement turns them green. The targeted second reading costs about half of a full second reading.
- **Traffic light per field**: 🟢 trusted, 🟡 to check, 🔴 missing or invalid. Confirming a document with yellow or red fields is not allowed.
- **Human review and audit trail**: Streamlit review app; every correction is logged (field, before, after, user, time) and feeds a learned catalogue.
- **REST API (FastAPI)** with API-key authentication and background jobs, to plug it into an ERP or a maintenance assistant; Excel and JSON export for a knowledge base.
- **Docker packaging** for on-premise installs (`docker compose up -d`), with CI that runs the tests and smoke-tests the container on every push.
- **Runs on-premise**: models are pluggable (Claude via API, or an open model such as Qwen-VL with LoRA on a local GPU), so confidential documents can stay inside the company.

## Try it in two minutes (no API key, no cost)
```bash
pip install -r requirements.txt
python elabora.py esempi/documenti --progetto config/progetto_demo.yaml --archivio dati
streamlit run app.py -- --progetto config/progetto_demo.yaml --archivio dati   # review app
uvicorn api:crea_app --factory --port 8001                                    # REST API, docs at /docs
python -m pytest tests -q                                                     # tests
```
The demo uses a fictitious company (KYROS) with real handwriting; model readings are pre-recorded and include typical
reading errors, so you can watch the catalogue correction, the second opinion and the review flow without any model.
To measure accuracy on real documents, `misura.py` compares models against a hand-checked test bench (exact fields, exact table cells, share of green fields and how often a green field is actually right, cost per document).

**Stack**: Python, FastAPI, Pydantic, Docker, GitHub Actions, Streamlit, SQLite, pandas, Pillow, pypdfium2, Tesseract, Anthropic API, Qwen-VL / Unsloth (local), pytest.

*The rest of this README is in Italian.*

---

# Document AI – lettura e revisione di documenti compilati a mano (MVP)

Prodotto per PMI che ricopiano a mano nel gestionale moduli cartacei (schede di riparazione, rapportini,
bolle, checklist). Il sistema legge PDF o foto, estrae i dati, li **verifica**, segnala con un **semaforo**
solo i campi da controllare e li esporta.

```
PDF / foto ─► acquisizione ─► lettura (modello) ─► verifica ─► seconda opinione ─► semaforo ─► revisione ─► export
              pagine,          Sonnet / locale      catalogo,    solo se ci sono     🟢 🟡 🔴      app web     Excel/CSV
              fronte/retro                          formati      campi gialli
```

## Configurazioni previste
| | Cloud (standard) | In casa |
|---|---|---|
| Lettore | modello a pagamento (es. Claude Sonnet) | modello aperto addestrato sui moduli del cliente (es. Qwen3-VL-8B + LoRA) |
| Seconda opinione | secondo modello (es. Claude Opus) solo sui documenti con campi gialli | facoltativa |
| Dati | escono verso il fornitore dell'API (serve accordo sul trattamento dati) | non escono dall'azienda |

Si sceglie nel file di configurazione del cliente (`modelli:`), senza toccare il codice.

## Piu' tipi di documento (progetto)
Un cliente puo' avere piu' tipi di documento (schede, DDT, rapportini...). Il **file di progetto** li elenca, ognuno
con la sua configurazione (`config/progetto_demo.yaml`). Il tipo viene riconosciuto automaticamente:
1. **parole chiave** stampate in alto (`riconoscimento:` nella configurazione del tipo; gratis, serve tesseract);
2. **nome del file** (`per_nome_file:` nel progetto);
3. **modello economico** (es. Claude Haiku) che guarda la prima pagina (`classificatore:` nel progetto).
Se nessuno decide, il documento resta "da classificare": in revisione l'operatore sceglie il tipo e preme
**Leggi come questo tipo**. Il cambio di tipo viene registrato tra le correzioni. L'export ha un foglio per tipo.

## Nuovo cliente o nuovo documento: bozza automatica della configurazione
```bash
python proponi_config.py esempi_cliente/ --uscita config/rapportino.yaml --cliente "Impianti Rossi Srl"
```
Il modello guarda 5-10 documenti e propone campi, tabella, regole e parole di riconoscimento; le proposte vengono
unite tenendo i campi presenti in almeno il 30% degli esempi. Il file e' una **bozza**: va controllata, poi si
aggiungono i cataloghi e si misura con `misura.py`.

## Struttura
```
config/cliente_esempio.yaml   configurazione di un cliente: campi, tabella, regole, cataloghi, modelli, soglie
config/cliente_demo.yaml      come sopra ma con letture preimpostate (prova senza chiavi API)
config/ddt_demo.yaml          secondo tipo di documento dimostrativo (DDT)
config/progetto_demo.yaml     progetto con due tipi: scheda di riparazione + DDT
docai/progetto.py             progetto con piu' tipi, scelta del motore per tipo
docai/classifica.py           riconoscimento del tipo (parole chiave, nome file, modello)
docai/proposta.py             bozza di configurazione da documenti di esempio
proponi_config.py             riga di comando per la bozza di configurazione
docai/config.py               caricamento configurazione e cataloghi
docai/acquisizione.py         PDF/foto -> pagine; pagine vuote scartate; piu' documenti in un PDF
docai/prompt.py               prompt generato dalla configurazione
docai/lettori.py              lettori: anthropic (con cache del prompt), locale (GPU), finto (demo)
docai/verifica.py             idem, formati, date, catalogo con confusioni tipiche (O/0, S/5, B/8...), semaforo
docai/pipeline.py             flusso completo + seconda opinione sui campi gialli
docai/archivio.py             SQLite + immagini: documenti, correzioni (chi/quando), esportazione
app.py                        app web di revisione (Streamlit)
api.py                        API REST (FastAPI) per collegare gestionali, ERP e altri programmi
tests/test_api.py             test dell'API sulla demo (nessuna chiave, nessun costo)
Dockerfile, docker-compose.yml immagine e avvio presso il cliente (vedi INSTALLAZIONE.md)
elabora.py                    elaborazione a lotti da riga di comando
misura.py                     banco di prova: misura i modelli sui documenti del cliente prima di partire
```

## Avvio rapido (demo, senza chiavi)
```bash
pip install -r requirements.txt
python elabora.py esempi/documenti --progetto config/progetto_demo.yaml --archivio dati
streamlit run app.py -- --progetto config/progetto_demo.yaml --archivio dati
```
La demo contiene **tre schede di riparazione compilate a mano** (azienda fittizia KYROS, schede sintetiche con
scrittura a mano vera), un DDT stampato e un documento non configurato. Le letture dei modelli sono preimpostate
(`esempi/letture_demo.json`) e contengono errori tipici della scrittura a mano, per vedere il sistema al lavoro:
- codici letti male (`SCA447IN`, `CAV22I0`, `GUA442O`) corretti col catalogo ricambi e confermati dal secondo modello
  (riquadro "correzioni automatiche");
- scheda 1: il **Seriale** e' giallo (letto `96I656`, il secondo modello legge `961656`): scegli e conferma;
- scheda 3: il **Tempo** e' giallo (70 o 20?): guarda l'immagine e correggi;
- scheda 2: tutto verde, confermata automaticamente;
- il documento non riconosciuto chiede il tipo all'operatore.
Poi **Esporta**: un foglio per tipo di documento + registro delle correzioni.

## Uso reale
1. Copia `config/cliente_esempio.yaml` e adattalo: campi, tabella, regole del modulo, catalogo ricambi/clienti.
2. Imposta la chiave API come variabile d'ambiente (mai nel codice): `ANTHROPIC_API_KEY=...`
3. Prima di partire, prepara un **banco di prova** (20-30 documenti con la lettura corretta in `.json`) e misura:
   `python misura.py banco/ --config config/cliente.yaml --modelli anthropic:claude-sonnet-5 anthropic:claude-opus-5-5`
4. Elabora: dalla app (sezione Carica) oppure a lotti con `elabora.py`.
5. Se un PDF contiene piu' documenti, indica le parole della prima pagina (es. `--inizio "COPIA RIPARAZIONE"`);
   serve tesseract installato. Senza, ogni file e' un documento.

## API REST (FastAPI)
Per collegare il Document AI a un gestionale, a un ERP o all'assistente di manutenzione senza passare dall'app.
```bash
uvicorn api:crea_app --factory --port 8001          # demo; per un cliente: DOCAI_PROGETTO=config/cliente.yaml
```
Documentazione interattiva (si prova dal browser): http://localhost:8001/docs
| Metodo | Percorso | Cosa fa |
|---|---|---|
| POST | `/api/lavori` | mette in coda un PDF o un'immagine e risponde subito con l'id del lavoro (**per i gestionali**) |
| GET | `/api/lavori/{id}` | stato del lavoro: `in_coda`, `in_corso`, `completato` (con l'esito) o `errore` |
| POST | `/api/documenti` | come sopra ma aspetta la lettura (documenti singoli, prove) |
| GET | `/api/documenti?stato=da_rivedere` | elenco documenti |
| GET | `/api/documenti/{id}` | risultato con il semaforo di ogni campo |
| GET | `/api/documenti/{id}/pagine/{n}` | immagine della pagina |
| PUT | `/api/documenti/{id}/revisione` | correzioni dell'operatore e conferma (rifiutata se restano gialli o rossi) |
| GET | `/api/statistiche` | documenti, % verdi, correzioni, costo |
| GET | `/api/esporta` | Excel con documenti, righe e registro correzioni |
| GET | `/api/salute` | stato del servizio (sempre senza chiave) |

**Autenticazione**: con `DOCAI_CHIAVI=chiave1,chiave2` ogni chiamata deve avere l'intestazione `X-API-Key`.
Senza la variabile l'API è aperta (solo per la demo). I documenti in coda vengono letti uno alla volta.
Variabili d'ambiente: `DOCAI_PROGETTO`, `DOCAI_ARCHIVIO`, `DOCAI_CHIAVI`, `ANTHROPIC_API_KEY`.
Esempio: `curl -H "X-API-Key: ..." -F "file=@scheda.pdf" http://localhost:8001/api/lavori`
Test: `python -m pytest tests -q`

## Installazione presso il cliente (Docker)
`docker compose up -d` avvia l'API (porta 8001) e l'app di revisione (porta 8501); archivio e configurazione del
cliente restano in cartelle esterne (`dati/`, `config/`). Istruzioni complete in [INSTALLAZIONE.md](INSTALLAZIONE.md).
La CI su GitHub esegue i test e costruisce e prova il container a ogni push.

## Export per la knowledge base
Un file JSON per ogni documento confermato (formato `docai-scheda/1`), letto dal progetto **kb-riparazioni**:
app, sezione Esporta, "Prepara lo zip JSON", oppure `python elabora.py ... --esporta-json cartella/`.
Per ogni valore: `valore`, `colore_lettura` (semaforo al momento della lettura, conservato anche dopo la conferma)
e `origine` (`letto` | `corretto`).

## Semaforo
- 🟢 **verde**: stampato, verificato sul catalogo, o confermato da due modelli -> entra senza controllo
- 🟡 **giallo**: incerto per il modello, fuori formato, codice non trovato o corretto, modelli in disaccordo -> l'operatore controlla
  (accanto: motivo e alternative proposte)
- 🔴 **rosso**: lettura fallita

**Regole di plausibilita'** (nella configurazione, per campo):
- `min:` / `max:` per i numeri: fuori intervallo -> giallo (es. tempo di riparazione 1-480 minuti);
- `doppia_lettura: true` per i campi importanti (seriale, date, tempi): verdi solo se una seconda lettura
  indipendente conferma lo stesso valore (costa la seconda opinione mirata su quasi ogni documento);
- IDEM nelle tabelle: il modello trascrive le virgolette cosi' come sono e il programma le completa con la riga sopra
  (anche parziali: `" (ROTTO)`), invece di lasciarle interpretare al modello.

**Catalogo imparato dalle conferme** (funziona anche se il cliente non ha cataloghi):
- ogni documento confermato insegna i valori giusti: colonne di tipo `codice` senza catalogo del cliente e campi con
  `impara: true`. Un valore gia' visto e' verde; uno *simile* a un valore gia' visto diventa giallo con la proposta;
- `segue: codice` su una colonna (es. descrizione): per lo stesso codice ci si aspetta la stessa descrizione;
- `giallo_se_nuovo: true`: un valore mai visto prima e' giallo (utile nelle prime settimane);
- `controllo_operatore: true`: il campo e' sempre giallo, lo controlla sempre l'operatore.
Il foglio Correzioni registra anche il **colore che il campo aveva prima** (`colore_prima`): i "verde" corretti sono
gli errori sfuggiti al semaforo, la misura piu' importante della qualita'.
Se l'operatore scrive un valore che non e' nel catalogo, l'app lo avvisa dopo il salvataggio.

**Seconda opinione mirata** (predefinita): il secondo modello non rilegge tutto, risponde solo sui campi gialli
(es. "il seriale e' 96I656 o 961656?"). Costa circa la meta' della rilettura completa. Per tornare alla rilettura
completa (che trova anche righe saltate dal primo modello) aggiungi nella configurazione `seconda_opinione_modo: completa`.

Ogni correzione viene registrata (campo, prima, dopo, operatore, ora): serve a misurare la qualita' nel tempo e,
per la configurazione in casa, a riaddestrare il modello del cliente.

## Prossime tappe
- collegamento diretto a ERP/gestionale (oggi: Excel/CSV)
- piu' tabelle nello stesso documento
- lettore locale con modello addestrato (codice pronto in `lettori.py`, da provare su GPU)
- parte 1 (analisi, previsioni, assistente) e parte 2 (assistente al tecnico)

**Nota:** i prezzi dei modelli in `docai/lettori.py` (LISTINO) sono indicativi: verificali sul listino del fornitore.
