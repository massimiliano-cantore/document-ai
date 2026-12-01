"""Test dell'API sulla configurazione demo (lettore finto: nessuna chiave API, nessun costo).
Avvio: python -m pytest tests -q
"""
import io
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(RADICE)

from api import crea_app  # noqa: E402


def _immagine(testo: str) -> bytes:
    img = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(img)
    for y in range(100, 1600, 60):   # righe del modulo: la pagina non deve sembrare bianca
        d.line((80, y, 1160, y), fill="black", width=3)
    d.text((100, 40), testo, fill="black")
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def client(tmp_path):
    app = crea_app("config/progetto_demo.yaml", str(tmp_path / "archivio"))
    with TestClient(app) as c:
        yield c


def _carica(client, nome="scheda_001.png", testo="SCHEDA RIPARAZIONE 001", **form):
    return client.post("/api/documenti", files={"file": (nome, _immagine(testo), "image/png")},
                       data={"tipo": "scheda_riparazione", **form})


def test_salute(client):
    r = client.get("/api/salute")
    assert r.status_code == 200
    assert "scheda_riparazione" in r.json()["tipi"]


def test_carica_leggi_e_pagina(client):
    r = _carica(client)
    assert r.status_code == 200, r.text
    doc = r.json()["documenti"][0]
    assert doc["id"] and doc["tipo"] == "scheda_riparazione"
    assert sum(doc["semaforo"].values()) > 0

    d = client.get(f"/api/documenti/{doc['id']}").json()
    assert "campi" in d["risultato"] and d["semaforo"] == doc["semaforo"]

    p = client.get(f"/api/documenti/{doc['id']}/pagine/1")
    assert p.status_code == 200 and p.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/documenti/{doc['id']}/pagine/9").status_code == 404
    assert len(client.get("/api/documenti").json()) == 1


def test_stesso_file_saltato(client):
    _carica(client)
    r = _carica(client)
    assert r.json()["documenti"][0]["saltato"]


def test_revisione_e_conferma(client):
    did = _carica(client).json()["documenti"][0]["id"]
    ris = client.get(f"/api/documenti/{did}").json()["risultato"]
    celle = list(ris["campi"].values()) + [c for riga in ris["righe"] for c in riga.values()]
    da_correggere = [c for c in celle if c["stato"] != "verde"]

    if da_correggere:   # confermare con campi gialli o rossi non e' permesso
        r = client.put(f"/api/documenti/{did}/revisione", json={"risultato": ris, "utente": "max", "conferma": True})
        assert r.status_code == 409

    for c in celle:
        c["stato"] = "verde"
    r = client.put(f"/api/documenti/{did}/revisione", json={
        "risultato": ris, "utente": "max", "conferma": True,
        "modifiche": [{"campo": "seriale", "prima": "A", "dopo": "B", "colore_prima": "giallo"}]})
    assert r.status_code == 200 and r.json()["stato"] == "confermato"
    assert client.get("/api/statistiche").json()["confermati"] == 1
    assert client.get("/api/documenti?stato=confermato").json()[0]["id"] == did


def test_errori(client):
    assert client.get("/api/documenti/999").status_code == 404
    r = client.post("/api/documenti", files={"file": ("nota.txt", b"ciao", "text/plain")})
    assert r.status_code == 415
    assert _carica(client, tipo="inesistente").status_code == 422
    assert client.put("/api/documenti/999/revisione",
                      json={"risultato": {"campi": {}, "righe": []}, "utente": "max"}).status_code == 404


def test_pagina_bianca(client):
    b = io.BytesIO()
    Image.new("RGB", (1240, 1754), "white").save(b, "PNG")
    r = client.post("/api/documenti", files={"file": ("bianca.png", b.getvalue(), "image/png")})
    assert r.status_code == 422


def test_esporta(client):
    _carica(client)
    r = client.get("/api/esporta")
    assert r.status_code == 200 and r.content[:2] == b"PK"   # file xlsx
