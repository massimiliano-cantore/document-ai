"""Bozza automatica della configurazione: il modello guarda alcuni documenti di esempio e propone
campi, tabella e regole. Le proposte dei singoli documenti vengono unite: si tengono i campi che compaiono
in almeno una certa quota dei documenti. Il risultato e' una BOZZA da rivedere a mano."""
from __future__ import annotations

import collections
import re

import yaml

PROMPT_PROPOSTA = """Stai aiutando a configurare un sistema che estrae dati da documenti aziendali compilati (anche a mano).
Guarda il documento e descrivi QUALI informazioni contiene, in modo che si possano estrarre da tutti i documenti dello stesso tipo.
Non trascrivere i valori: descrivi i campi.

Rispondi solo con JSON:
{
 "documento": "nome breve del tipo di documento (es. Rapportino di intervento)",
 "descrizione": "una frase: com'e' fatto (pagine, parti stampate, parti a mano)",
 "parole_riconoscimento": ["1-3 scritte stampate sempre presenti in alto, utili a riconoscere questo tipo"],
 "campi": [{"nome": "nome_in_minuscolo_con_underscore", "etichetta": "come e' scritto sul modulo",
            "tipo": "testo|data|numero|codice|si_no", "stampato": true/false, "lungo": true/false}],
 "tabella": null oppure {"nome": "righe", "etichetta": "...", "colonne": [{"nome": "...", "etichetta": "...", "tipo": "testo|data|numero|codice"}]},
 "regole": ["particolarita' utili per leggerlo bene, es. 'la tabella continua sul retro', 'le quantita' sono in pezzi'"]
}"""


def _nome(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s or "").lower()).strip("_")[:40] or "campo"


def unisci(proposte: list[dict], quota: float = 0.3) -> dict:
    proposte = [p for p in proposte if isinstance(p, dict) and p]
    n = max(len(proposte), 1)

    def piu_comune(chiave):
        v = [p.get(chiave) for p in proposte if p.get(chiave)]
        return collections.Counter(v).most_common(1)[0][0] if v else ""

    def unisci_campi(liste, soglia):
        conta, primo, tipi = collections.Counter(), {}, collections.defaultdict(collections.Counter)
        ordine = {}
        for lst in liste:
            for i, c in enumerate(lst or []):
                if not isinstance(c, dict):
                    continue
                k = _nome(c.get("nome") or c.get("etichetta"))
                conta[k] += 1
                primo.setdefault(k, c)
                tipi[k][c.get("tipo", "testo")] += 1
                ordine.setdefault(k, i)
        out = []
        for k in sorted(conta, key=lambda x: ordine[x]):
            if conta[k] / n >= soglia:
                c = dict(primo[k], nome=k, tipo=tipi[k].most_common(1)[0][0])
                c["_presente_in"] = f"{conta[k]}/{n}"
                out.append({x: v for x, v in c.items() if v not in (None, False, "")})
        return out

    campi = unisci_campi([p.get("campi") for p in proposte], quota)
    tab = [p["tabella"] for p in proposte if isinstance(p.get("tabella"), dict)]
    tabella = None
    if tab and len(tab) / n >= quota:
        tabella = {"nome": _nome(tab[0].get("nome") or "righe"), "etichetta": tab[0].get("etichetta", "Righe"),
                   "colonne": unisci_campi([t.get("colonne") for t in tab], quota)}
    regole = collections.Counter(r for p in proposte for r in (p.get("regole") or []) if isinstance(r, str))
    parole = collections.Counter(w for p in proposte for w in (p.get("parole_riconoscimento") or []) if isinstance(w, str))
    return {"documento": piu_comune("documento"), "descrizione_documento": piu_comune("descrizione"),
            "riconoscimento": [w for w, c in parole.most_common(3) if c / n >= quota],
            "campi": campi, "tabella": tabella, "regole": [r for r, _ in regole.most_common(8)]}


def in_yaml(bozza: dict, cliente: str = "") -> str:
    regole_base = ["'n' o le virgolette in una cella significano IDEM: scrivi il valore della riga sopra.",
                   "'/' o un trattino significa campo vuoto: usa null.",
                   "Trascrivi quello che e' scritto, senza correggere. Se illeggibile scrivi la lettura migliore e mettila in campi_incerti."]
    d = {"cliente": cliente or "DA COMPLETARE", "documento": bozza["documento"],
         "descrizione_documento": bozza["descrizione_documento"], "riconoscimento": bozza["riconoscimento"],
         "campi": [{k: v for k, v in c.items() if not k.startswith("_")} for c in bozza["campi"]]}
    if bozza["tabella"] and bozza["tabella"]["colonne"]:
        t = dict(bozza["tabella"])
        t["colonne"] = [{k: v for k, v in c.items() if not k.startswith("_")} for c in t["colonne"]]
        d["tabella"] = t
    d["regole"] = bozza["regole"] + [r for r in regole_base if r not in bozza["regole"]]
    d["cataloghi"] = {}
    d["modelli"] = {"lettore": {"tipo": "anthropic", "modello": "claude-sonnet-5"},
                    "seconda_opinione": {"tipo": "anthropic", "modello": "claude-opus-5-5"}}
    intest = ("# BOZZA generata automaticamente da documenti di esempio: CONTROLLALA prima di usarla.\n"
              "# Da fare: nomi e tipi dei campi, regole del modulo, cataloghi (codici, clienti...) per la verifica.\n"
              "# Presenza dei campi negli esempi: " + ", ".join(f"{c['nome']} {c['_presente_in']}" for c in bozza["campi"]) + "\n")
    return intest + yaml.safe_dump(d, allow_unicode=True, sort_keys=False, width=120)
