"""Riga di comando: elabora una cartella (o un file) di PDF/immagini e li mette in archivio.

Esempi:
  python elabora.py documenti/ --progetto config/progetto_demo.yaml --archivio dati/
  python elabora.py documenti/ --progetto config/cliente_esempio.yaml --archivio dati/ --esporta risultati.xlsx
  python elabora.py documenti/ --progetto ... --inizio "COPIA RIPARAZIONE" --max-pagine 2   # piu' documenti per PDF
--progetto accetta sia un progetto con piu' tipi di documento sia la configurazione di un solo tipo.
Chiave API: variabile d'ambiente ANTHROPIC_API_KEY (mai scritta nel codice).
"""
import argparse
import glob
import hashlib
import os

from docai import acquisizione
from docai.archivio import Archivio
from docai.progetto import Progetto
from docai.verifica import conta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ingresso")
    ap.add_argument("--progetto", "--config", dest="progetto", required=True)
    ap.add_argument("--archivio", default="dati")
    ap.add_argument("--inizio", nargs="*", default=None, help="parole che indicano la prima pagina di un documento")
    ap.add_argument("--max-pagine", type=int, default=2)
    ap.add_argument("--tipo", default=None, help="forza il tipo di documento (salta il riconoscimento)")
    ap.add_argument("--esporta", default=None, help="file .xlsx o .csv da creare alla fine")
    ap.add_argument("--esporta-json", default=None, help="cartella: un JSON per ogni documento confermato (knowledge base)")
    ap.add_argument("--rileggi", action="store_true", help="rilegge anche i documenti gia' presenti (si paga di nuovo)")
    a = ap.parse_args()

    prog, arch = Progetto(a.progetto), Archivio(a.archivio)
    file = [a.ingresso] if os.path.isfile(a.ingresso) else sorted(
        f for f in glob.glob(os.path.join(a.ingresso, "**", "*"), recursive=True)
        if os.path.splitext(f)[1].lower() in acquisizione.ESTENSIONI_IMMAGINE | {".pdf"})
    if not file:
        print("Nessun PDF o immagine trovato in", a.ingresso)
    spesa = 0.0
    prog.impara(arch)
    for f in file:
        imp = hashlib.sha1(open(f, "rb").read()).hexdigest()
        gia = None if a.rileggi else (arch.gia_presente(imp) or arch.stesso_nome(f))
        if gia:
            print(f"saltato {os.path.basename(f)}: gia' in archivio (documento {gia})")
            continue
        pagine = acquisizione.pagine_da_file(f)
        for j, doc in enumerate(acquisizione.raggruppa(pagine, a.inizio, a.max_pagine), 1):
            simile = None if a.rileggi else arch.stesso_documento(doc[0])
            if simile:
                print(f"saltato {os.path.basename(f)}#{j}: stesso documento gia' in archivio (documento {simile})")
                continue
            esito = prog.elabora(doc, f, a.tipo)
            nome = f if j == 1 else f"{f}#{j}"
            did = arch.aggiungi(nome, doc, esito, f"{imp}#{j}")
            k = conta(esito["risultato"])
            spesa += esito["costo"]
            print(f"doc {did}: {os.path.basename(nome)}  [{prog.etichetta(esito['tipo'])} - {esito['classificazione']}]"
                  f"  verdi {k['verde']}  gialli {k['giallo']}  rossi {k['rosso']}  ${esito['costo']:.4f}")
    print("statistiche:", arch.statistiche(), f"| spesa di questa esecuzione ${spesa:.3f}")
    if a.esporta:
        print("esportato:", arch.esporta(a.esporta, etichette={t: prog.etichetta(t) for t in prog.tipi}))
    if a.esporta_json:
        print("schede JSON:", arch.esporta_json(a.esporta_json), "in", a.esporta_json)


if __name__ == "__main__":
    main()
