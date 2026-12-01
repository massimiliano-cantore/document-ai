# Installazione presso il cliente (Docker)

Document AI gira in due container sulla macchina del cliente:
- **api** (porta 8001): il gestionale invia i documenti e riceve i dati;
- **revisione** (porta 8501): l'app web in cui l'operatore controlla i campi gialli.

I documenti e l'archivio restano sul PC o server del cliente. Fanno eccezione le configurazioni con il lettore
`anthropic`: in quel caso le immagini vengono inviate ad Anthropic per la lettura, e il cliente va informato.

## 1. Requisiti
- **Server Linux** (consigliato): Docker Engine con il plugin compose, gratuiti.
- **Windows 10/11 o macOS**: Docker Desktop. È gratuito solo per le aziende con meno di 250 dipendenti **e** meno di
  10 milioni di dollari di fatturato; sopra una delle due soglie serve un abbonamento Docker.
- 4 GB di RAM liberi e qualche GB di disco per l'archivio (circa 0,5 MB per pagina).
- Lettore locale su GPU (modello aperto, senza invio di dati all'esterno): scheda NVIDIA, driver e NVIDIA Container
  Toolkit. **Non ancora incluso in questa immagine**: per ora l'immagine supporta il lettore `anthropic` e la demo.

## 2. Cartella di installazione
```
document-ai/
├── docker-compose.yml
├── .env            ← copiato da .env.esempio e compilato
├── config/         ← configurazione del cliente (preparata dal fornitore)
│   ├── progetto.yaml
│   ├── scheda.yaml, ddt.yaml ...
│   └── catalogo_ricambi.txt, clienti.txt ...
└── dati/           ← archivio: creato al primo avvio, va incluso nei backup
```
I percorsi dei cataloghi nei file YAML sono relativi alla cartella `config/`.

## 3. Primo avvio
```bash
cp .env.esempio .env                 # su Windows: copy .env.esempio .env
# genera una chiave per il gestionale e scrivila in DOCAI_CHIAVI dentro .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
docker compose up -d                 # la prima volta costruisce l'immagine (qualche minuto)
docker compose ps                    # entrambi i servizi devono risultare "healthy"
```
Verifica:
- http://SERVER:8501 → app di revisione
- http://SERVER:8001/docs → documentazione interattiva dell'API (pulsante "Authorize" per inserire la chiave)

Prova senza configurazione del cliente: in `.env` imposta `DOCAI_PROGETTO=/app/config/progetto_demo.yaml`.

## 4. Collegamento del gestionale
```bash
# invia un documento: risponde subito con l'id del lavoro
curl -H "X-API-Key: LA_CHIAVE" -F "file=@scheda.pdf" http://SERVER:8001/api/lavori
# controlla lo stato finche' non e' "completato" (o "errore")
curl -H "X-API-Key: LA_CHIAVE" http://SERVER:8001/api/lavori/ID_LAVORO
# dati completi del documento, con il semaforo per campo
curl -H "X-API-Key: LA_CHIAVE" http://SERVER:8001/api/documenti/ID_DOCUMENTO
# documenti gia' confermati dall'operatore, pronti per l'import
curl -H "X-API-Key: LA_CHIAVE" "http://SERVER:8001/api/documenti?stato=confermato"
```
Regola consigliata: importare solo i documenti confermati, oppure quelli tutti verdi.
Lo stato dei lavori è tenuto in memoria e si perde al riavvio; i documenti già letti restano in archivio.

## 5. Gestione
| Operazione | Comando |
|---|---|
| Log | `docker compose logs -f api` |
| Arresto / riavvio | `docker compose down` / `docker compose up -d` |
| Aggiornamento | sostituire i file del programma, poi `docker compose up -d --build` |
| Backup | copiare la cartella `dati/` (con i servizi fermi, oppure con `sqlite3 dati/archivio.db ".backup copia.db"`) |
| Nuova chiave | aggiungerla a `DOCAI_CHIAVI` in `.env`, poi `docker compose up -d` |

## 6. Sicurezza
- Il file `.env` contiene le chiavi: non va inviato per email né pubblicato.
- L'API è pensata per la **rete interna**. Per esporla su internet serve un proxy HTTPS davanti (per esempio nginx o
  Caddy) e un firewall che limiti gli indirizzi ammessi.
- L'app di revisione (porta 8501) non ha password: deve restare raggiungibile solo dalla rete interna.
