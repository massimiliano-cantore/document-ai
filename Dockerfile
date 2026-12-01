# Document AI - immagine unica per API e app di revisione.
# Costruzione:  docker build -t document-ai .
# Uso tipico:   docker compose up -d   (vedi docker-compose.yml e INSTALLAZIONE.md)
FROM python:3.12-slim

# Tesseract serve solo a riconoscere la prima pagina quando un PDF contiene piu' documenti
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ita tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pytesseract

COPY docai/ docai/
COPY config/ config/
COPY esempi/ esempi/
COPY api.py app.py elabora.py misura.py proponi_config.py ./

# utente senza privilegi; /dati = archivio (volume), /config = configurazione del cliente (volume)
RUN useradd --create-home --uid 1000 docai && mkdir -p /dati /config && chown docai:docai /dati
USER docai

ENV PYTHONUNBUFFERED=1 \
    DOCAI_PROGETTO=/app/config/progetto_demo.yaml \
    DOCAI_ARCHIVIO=/dati

EXPOSE 8001 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://localhost:8001/api/salute', timeout=4)" || exit 1

CMD ["uvicorn", "api:crea_app", "--factory", "--host", "0.0.0.0", "--port", "8001"]
