"""Verifica automatica e semaforo per campo.

Ogni valore diventa {"valore", "stato", "motivo", "alternative"} con stato:
  verde  = verificato (o stampato e sicuro): entra direttamente
  giallo = da controllare (incerto, fuori formato, codice non trovato o corretto)
  rosso  = lettura fallita
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from .config import Config

VERDE, GIALLO, ROSSO = "verde", "giallo", "rosso"
IDEM = {"N", "U", '"', "''", "//", "II", "11", "IDEM", "”", "“", "〃"}
# caratteri che la scrittura a mano confonde spesso: si confrontano "come se fossero uguali"
CONFUSIONI = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "T": "7", "S": "5", "Z": "2",
                            "B": "8", "G": "6", "A": "4"})


def chiave(v) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


def vuoto(v) -> bool:
    return v is None or str(v).strip() in ("", "-", "/", "null", "None")


class Catalogo:
    def __init__(self, voci: list[str]):
        self.voci = sorted({chiave(v) for v in voci if chiave(v)})
        self.esatte = set(self.voci)
        self.originale = {chiave(v): v for v in voci}
        self.confuse = {}
        for v in self.voci:
            self.confuse.setdefault(v.translate(CONFUSIONI), []).append(v)

    def cerca(self, valore, soglia: float, stacco: float) -> tuple[str, str | None, list[str]]:
        """-> (esito, voce_proposta, alternative). esito: valido | corretto | sconosciuto"""
        k = chiave(valore)
        if not k:
            return "vuoto", None, []
        if k in self.esatte:
            return "valido", self.originale[k], []
        kc = k.translate(CONFUSIONI)
        if len(self.confuse.get(kc, [])) == 1:
            v = self.confuse[kc][0]
            return "corretto", self.originale[v], []
        cand = [v for v in self.voci if abs(len(v) - len(k)) <= 2]
        punti = sorted(((difflib.SequenceMatcher(None, kc, v.translate(CONFUSIONI)).ratio(), v) for v in cand), reverse=True)[:3]
        if punti and punti[0][0] >= soglia and (len(punti) == 1 or punti[0][0] - punti[1][0] >= stacco):
            return "corretto", self.originale[punti[0][1]], [self.originale[p[1]] for p in punti[1:]]
        return "sconosciuto", None, [self.originale[p[1]] for p in punti if p[0] >= soglia - 0.15]


IDEM_PARZIALE = re.compile(r'^\s*(["\u201c\u201d\u3003]|\'\'|[nN])\s*(\(.*\))\s*$')


def risolvi_idem(righe: list[dict], risolte: set | None = None) -> list[dict]:
    """Completa gli IDEM (virgolette, 'n') con la riga sopra. Anche parziale: '" (ROTTO)' sotto
    'SOSTITUZIONE (MANCANTE)' -> 'SOSTITUZIONE (ROTTO)'. Le celle completate finiscono in `risolte` (i, colonna)."""
    prec = {}
    for i, r in enumerate(righe):
        for k, v in list(r.items()):
            if k not in prec or vuoto(prec[k]):
                continue
            m = IDEM_PARZIALE.match(str(v or ""))
            if str(v or "").strip().upper().replace(" ", "") in IDEM:
                r[k] = prec[k]
            elif m:
                fuori = re.sub(r"\s*\(.*\)\s*$", "", str(prec[k]))
                dentro = m.group(2)[1:-1].strip()
                if dentro.upper().replace(" ", "") in IDEM | {"-"}:  # idem anche dentro la parentesi: '" ( " )'
                    pm = re.search(r"\((.*)\)\s*$", str(prec[k]))
                    dentro = pm.group(1) if pm else ""
                r[k] = fuori + (f" ({dentro})" if dentro else "")
            elif re.search(r"\(\s*([\"\u201c\u201d\u3003]|''|[nNuU]|-)\s*\)\s*$", str(v or "")):
                pm = re.search(r"\((.*)\)\s*$", str(prec[k]))
                r[k] = re.sub(r"\s*\(.*\)\s*$", "", str(v)) + (f" ({pm.group(1)})" if pm else "")
            else:
                continue
            if risolte is not None:
                risolte.add((i, k))
        prec = dict(r)
    return righe


def _data_plausibile(v) -> bool:
    s = str(v).strip()
    for f in ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            d = dt.datetime.strptime(s, f)
            return 1990 <= d.year <= dt.date.today().year + 1
        except ValueError:
            pass
    return False


def valuta_valore(valore, spec: dict, cfg: Config, incerto: bool, cataloghi: dict, seconda: bool = False) -> dict:
    """seconda=True: valutazione della seconda lettura (non si applica `doppia_lettura`)."""
    s = cfg.semaforo
    out = {"valore": valore, "stato": VERDE, "motivo": "", "alternative": []}
    if vuoto(valore):
        out.update(valore=None, stato=GIALLO if incerto else VERDE, motivo="vuoto" + (" (incerto)" if incerto else ""))
        return out
    motivi = []
    tipo = spec.get("tipo", "testo")
    if tipo == "data" and not _data_plausibile(valore):
        motivi.append("data non valida")
    if tipo == "numero" and not re.fullmatch(r"\s*\d+([.,]\d+)?\s*", str(valore)):
        motivi.append("non e' un numero")
    elif tipo == "numero":  # intervallo plausibile (min/max in configurazione)
        n = float(str(valore).replace(",", "."))
        if ("min" in spec and n < spec["min"]) or ("max" in spec and n > spec["max"]):
            motivi.append(f"fuori dall'intervallo abituale ({spec.get('min', '')}-{spec.get('max', '')})")
    if spec.get("formato") and not re.fullmatch(spec["formato"], str(valore).strip()):
        motivi.append("formato inatteso")
    nome_cat = spec.get("catalogo") or spec.get("anagrafica")
    if nome_cat and nome_cat in cataloghi:
        esito, proposta, alt = cataloghi[nome_cat].cerca(valore, s["soglia_catalogo"], s["stacco_catalogo"])
        out["alternative"] = alt
        if esito == "valido":
            out["valore"] = proposta
            out["motivo"] = "trovato in " + nome_cat
            if not motivi:
                return out  # verificato sul catalogo: verde anche se il modello era incerto
        elif esito == "corretto":
            out["valore"] = proposta
            motivi.append(f"letto '{valore}', corretto con {nome_cat}")
        else:
            motivi.append(f"non trovato in {nome_cat}")
    # catalogo imparato dalle conferme (solo se il cliente non ha un catalogo per questo campo)
    app = cataloghi.get("_appreso:" + spec.get("nome", "")) if not nome_cat else None
    if app is not None and not motivi:
        esito, proposta, alt = app.cerca(valore, s["soglia_catalogo"], s["stacco_catalogo"])
        if esito == "valido":
            out["valore"] = proposta
            out["motivo"] = "gia' visto in documenti confermati"
        elif esito == "corretto":  # simile a un valore gia' confermato: si propone, non si corregge da solo
            motivi.append(f"simile a '{proposta}' gia' visto in documenti confermati")
            out["alternative"] = [proposta] + alt
        elif spec.get("giallo_se_nuovo"):
            motivi.append("valore mai visto prima nei documenti confermati")
    if spec.get("controllo_operatore"):
        motivi.append("campo da controllare sempre")
    if incerto and s.get("giallo_se_incerto", True):
        motivi.append("il modello non e' sicuro")
    if not motivi and spec.get("doppia_lettura") and not seconda and not out["motivo"].startswith("gia' visto"):
        # campo critico: verde solo se confermato da una seconda lettura indipendente
        motivi.append("campo importante: serve conferma da una seconda lettura")
    if motivi:
        out.update(stato=GIALLO, motivo="; ".join(motivi))
    elif spec.get("stampato"):
        out["motivo"] = "stampato"
    return out


def verifica(lettura: dict, cfg: Config, cataloghi: dict, seconda: bool = False) -> dict:
    """lettura (JSON del modello) -> risultato con stato per ogni campo e per ogni cella della tabella."""
    incerti = {str(x).strip() for x in (lettura.get("campi_incerti") or [])}
    ris = {"campi": {}, "righe": []}
    for spec in cfg.campi:
        n = spec["nome"]
        ris["campi"][n] = valuta_valore(lettura.get(n), spec, cfg, n in incerti, cataloghi, seconda)
    if cfg.tabella:
        righe = [r for r in (lettura.get(cfg.tabella["nome"]) or []) if isinstance(r, dict)]
        risolte = set()
        righe = risolvi_idem([dict(r) for r in righe], risolte)
        for i, r in enumerate(righe):
            riga = {c["nome"]: valuta_valore(r.get(c["nome"]), c, cfg,
                                             f"{cfg.tabella['nome']}[{i}].{c['nome']}" in incerti, cataloghi, seconda)
                    for c in cfg.tabella["colonne"]}
            for (j, k) in risolte:
                if j == i and k in riga:
                    riga[k]["motivo"] = "; ".join(x for x in ("idem: completato dalla riga sopra", riga[k]["motivo"]) if x)
            _coerenza(riga, cfg, cataloghi)
            ris["righe"].append(riga)
    return ris


def _coerenza(riga: dict, cfg: Config, cataloghi: dict):
    """Colonne che dipendono da un'altra (es. descrizione `segue: codice`): se per quel codice e' gia' stata confermata
    una descrizione diversa, la cella diventa gialla con la descrizione abituale come proposta."""
    for col in cfg.tabella["colonne"]:
        guida = col.get("segue")
        coppie = cataloghi.get(f"_coppie:{guida}:{col['nome']}")
        if not guida or not coppie or guida not in riga or col["nome"] not in riga:
            continue
        attesa = coppie.get(chiave(riga[guida]["valore"]))
        c = riga[col["nome"]]
        if attesa and chiave(attesa) != chiave(c["valore"]):
            c.update(stato=GIALLO, alternative=[attesa] + [x for x in c["alternative"] if x != attesa],
                     motivo="; ".join(x for x in (c["motivo"], f"per {riga[guida]['valore']} di solito: '{attesa}'") if x))


def impara(confermati: list[dict], cfg: Config) -> dict:
    """Catalogo imparato: valori confermati per i campi/colonne con `impara: true` (e colonne di tipo codice
    senza catalogo del cliente), piu' le coppie per le colonne con `segue:`. Restituisce cataloghi aggiuntivi."""
    specs = list(cfg.campi) + (list(cfg.tabella["colonne"]) if cfg.tabella else [])
    voci, coppie = {}, {}
    for r in confermati:
        celle_doc = [(r["campi"], s) for s in cfg.campi] + [(rr, s) for rr in r.get("righe", []) for s in (cfg.tabella or {}).get("colonne", [])]
        for dove, s in celle_doc:
            c = dove.get(s["nome"])
            if not c or vuoto(c.get("valore")):
                continue
            if s.get("impara", s.get("tipo") == "codice" and not s.get("catalogo")):
                voci.setdefault(s["nome"], set()).add(str(c["valore"]))
            g = s.get("segue")
            if g and g in dove and not vuoto(dove[g].get("valore")):
                coppie.setdefault(f"_coppie:{g}:{s['nome']}", {})[chiave(dove[g]["valore"])] = str(c["valore"])
    out = {f"_appreso:{n}": Catalogo(sorted(v)) for n, v in voci.items()}
    out.update(coppie)
    return out


def celle(ris: dict):
    """Itera su tutte le celle del risultato: (percorso, cella)."""
    for n, c in ris["campi"].items():
        yield ("campi", n), c
    for i, r in enumerate(ris["righe"]):
        for n, c in r.items():
            yield ("righe", i, n), c


def conta(ris: dict) -> dict:
    k = {VERDE: 0, GIALLO: 0, ROSSO: 0}
    for _, c in celle(ris):
        k[c["stato"]] += 1
    return k
