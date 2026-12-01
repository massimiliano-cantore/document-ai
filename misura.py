"""Banco di prova per un nuovo cliente: misura uno o piu' modelli su documenti con lettura corretta nota.

Struttura del banco:  banco/doc001.pdf + banco/doc001.json (lettura corretta, stesso formato del JSON del modello)
Uso:
  python misura.py banco/ --config config/cliente.yaml --modelli anthropic:claude-sonnet-5 anthropic:claude-opus-5-5
Stampa, per ogni modello: % di campi esatti, % di celle della tabella esatte (dopo verifica sul catalogo),
quota di campi verdi e precisione dei verdi (quanto ci si puo' fidare del semaforo), costo medio per documento.
"""
import argparse
import difflib
import glob
import json
import os

from docai import acquisizione, config, lettori
from docai import verifica as V
from docai.pipeline import Motore


def abbina(vere, lette, colonne):
    usate, coppie = set(), []
    for v in vere:
        tv = " ".join(V.chiave(v.get(c)) for c in colonne)
        best, bi = 0.0, None
        for i, l in enumerate(lette):
            if i in usate:
                continue
            s = difflib.SequenceMatcher(None, tv, " ".join(V.chiave(l[c]["valore"]) for c in colonne if c in l)).ratio()
            if s > best:
                best, bi = s, i
        if bi is not None and best >= 0.4:
            usate.add(bi)
            coppie.append((v, lette[bi]))
        else:
            coppie.append((v, None))
    return coppie


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("banco")
    ap.add_argument("--config", required=True)
    ap.add_argument("--modelli", nargs="+", required=True, help="tipo:modello, es. anthropic:claude-sonnet-5")
    a = ap.parse_args()
    cfg = config.carica(a.config)
    motore = Motore(cfg)
    docs = sorted(f for f in glob.glob(os.path.join(a.banco, "*")) if not f.endswith(".json")
                  and os.path.exists(os.path.splitext(f)[0] + ".json"))
    print(len(docs), "documenti nel banco")
    colonne = [c["nome"] for c in cfg.tabella["colonne"]] if cfg.tabella else []
    for m in a.modelli:
        tipo, nome = m.split(":", 1)
        lett = lettori.crea({"tipo": tipo, "modello": nome})
        ok = tot = cok = ctot = verdi = verdi_ok = 0
        costo = 0.0
        for f in docs:
            vero = json.load(open(os.path.splitext(f)[0] + ".json", encoding="utf-8"))
            es = motore.elabora(acquisizione.pagine_da_file(f), lettore=lett, secondo=False)
            ris, costo = es["risultato"], costo + es["costo"]
            err = es["letture"][0].get("errore") if es["letture"] else None
            print(f"  {os.path.basename(f)}: {es['letture'][0]['secondi'] if es['letture'] else 0}s"
                  + (f"  ERRORE: {err}" if err else ""), flush=True)
            for n, c in ris["campi"].items():
                if V.vuoto(vero.get(n)):
                    continue
                giusto = V.chiave(c["valore"]) == V.chiave(vero.get(n))
                tot += 1; ok += giusto
                if c["stato"] == V.VERDE:
                    verdi += 1; verdi_ok += giusto
            for v, l in abbina(vero.get(cfg.tabella["nome"], []) if cfg.tabella else [], ris["righe"], colonne):
                for c in colonne:
                    if V.vuoto(v.get(c)):
                        continue
                    ctot += 1
                    giusto = l is not None and c in l and V.chiave(l[c]["valore"]) == V.chiave(v.get(c))
                    cok += giusto
                    if l is not None and c in l and l[c]["stato"] == V.VERDE:
                        verdi += 1; verdi_ok += giusto
        n = max(len(docs), 1)
        print(f"\n{m}\n  campi esatti {100*ok/max(tot,1):.0f}%   celle tabella esatte {100*cok/max(ctot,1):.0f}%"
              f"\n  campi verdi {100*verdi/max(tot+ctot,1):.0f}% del totale, di cui giusti {100*verdi_ok/max(verdi,1):.0f}%"
              f"\n  costo medio ${costo/n:.4f} per documento")


if __name__ == "__main__":
    main()
