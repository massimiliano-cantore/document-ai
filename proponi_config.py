"""Crea la BOZZA di configurazione per un nuovo tipo di documento partendo da 5-10 esempi.

Uso:
  python proponi_config.py esempi_cliente/ --uscita config/rapportino.yaml --cliente "Impianti Rossi Srl"
  (modello predefinito: anthropic:claude-sonnet-5; costo indicativo: pochi centesimi per documento)
Poi: controlla il file, aggiungi i cataloghi, prepara un banco di prova e misura con misura.py.
"""
import argparse
import glob
import os

from docai import acquisizione, lettori
from docai.proposta import PROMPT_PROPOSTA, in_yaml, unisci


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cartella")
    ap.add_argument("--uscita", required=True)
    ap.add_argument("--cliente", default="")
    ap.add_argument("--modello", default="anthropic:claude-sonnet-5")
    ap.add_argument("--max", type=int, default=10, help="numero massimo di documenti da analizzare")
    ap.add_argument("--quota", type=float, default=0.3, help="tieni i campi presenti in almeno questa quota di esempi")
    a = ap.parse_args()
    tipo, nome = a.modello.split(":", 1)
    lett = lettori.crea({"tipo": tipo, "modello": nome})
    file = sorted(f for f in glob.glob(os.path.join(a.cartella, "*"))
                  if os.path.splitext(f)[1].lower() in acquisizione.ESTENSIONI_IMMAGINE | {".pdf"})[:a.max]
    proposte, costo = [], 0.0
    for f in file:
        pagine = acquisizione.pagine_da_file(f)[:2]
        l = lett.leggi(pagine, PROMPT_PROPOSTA, focus="Descrivi i campi di questo documento. Solo JSON.")
        costo += l.costo
        print(f"{os.path.basename(f)}: {len(l.dati.get('campi') or [])} campi" + (f"  (errore: {l.errore})" if l.errore else ""))
        proposte.append(l.dati)
    bozza = unisci(proposte, a.quota)
    os.makedirs(os.path.dirname(os.path.abspath(a.uscita)), exist_ok=True)
    with open(a.uscita, "w", encoding="utf-8") as f:
        f.write(in_yaml(bozza, a.cliente))
    print(f"\nBozza scritta in {a.uscita}: {len(bozza['campi'])} campi, "
          f"tabella {'si' if bozza['tabella'] else 'no'}, {len(bozza['regole'])} regole. Costo ${costo:.3f}")


if __name__ == "__main__":
    main()
