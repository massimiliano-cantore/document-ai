"""App di revisione (Streamlit):  streamlit run app.py -- --progetto config/progetto_demo.yaml --archivio dati

1. Carica documenti (PDF o foto) -> il tipo viene riconosciuto, poi vengono letti, verificati e archiviati.
2. Coda di revisione: per ogni documento l'immagine a sinistra e i campi a destra, colorati col semaforo.
   L'operatore corregge solo i campi gialli e conferma.
3. Esporta in Excel/CSV i documenti confermati, con il registro delle correzioni.
"""
import argparse
import hashlib
import os
import sys
import tempfile

import streamlit as st
from PIL import Image

from docai import acquisizione
from docai import verifica as V
from docai.archivio import Archivio
from docai.progetto import Progetto

ap = argparse.ArgumentParser()
ap.add_argument("--progetto", "--config", dest="progetto", default="config/progetto_demo.yaml")
ap.add_argument("--archivio", default="dati")
args, _ = ap.parse_known_args(sys.argv[1:])

st.set_page_config(page_title="Lettura documenti", layout="wide")
ICONA = {V.VERDE: "🟢", V.GIALLO: "🟡", V.ROSSO: "🔴"}


@st.cache_resource
def progetto(prog_path, versione):
    return Progetto(prog_path)


prog = progetto(args.progetto, os.path.getmtime(args.progetto))   # si ricarica se cambia la configurazione
arch = Archivio(args.archivio)   # leggero: si riapre a ogni interazione (evita versioni vecchie in memoria)
ETICH = {t: prog.etichetta(t) for t in prog.tipi}
st.sidebar.title("📄 Lettura documenti")
st.sidebar.caption(f"Cliente: {prog.cliente or '-'}  \nTipi di documento: {', '.join(ETICH.values())}")
pagina = st.sidebar.radio("Sezione", ["Carica", "Revisione", "Esporta"])
utente = st.sidebar.text_input("Operatore", value=st.session_state.get("utente", ""))
st.session_state["utente"] = utente
s = arch.statistiche()
st.sidebar.metric("Documenti", s["documenti"], f"{s['confermati']} confermati")
if s["da_classificare"]:
    st.sidebar.warning(f"{s['da_classificare']} documenti da classificare")
st.sidebar.metric("Campi verdi", f"{s['verdi_%']}%")
st.sidebar.caption(f"Correzioni registrate: {s['correzioni']} · Spesa modelli: ${s['costo_totale_$']}")

# ------------------------------------------------------------------ Carica
if pagina == "Carica":
    st.header("Carica documenti")
    file = st.file_uploader("PDF o foto", type=["pdf", "jpg", "jpeg", "png", "tif", "tiff"], accept_multiple_files=True,
                            key=f"caricatore{st.session_state.get('caricatore', 0)}")
    scelta_tipo = st.selectbox("Tipo di documento", ["Riconosci automaticamente"] + list(ETICH.values()))
    tipo_forzato = None if scelta_tipo.startswith("Riconosci") else next(t for t, e in ETICH.items() if e == scelta_tipo)
    inizio = st.text_input("Parole che indicano la prima pagina di un documento (facoltativo, separate da virgola)",
                           help="Da usare se un PDF contiene piu' documenti. Vuoto = ogni file e' un documento.")
    rileggi = st.checkbox("Rileggi anche i documenti gia' presenti in archivio (si paga di nuovo)", value=False)
    if file and st.button("Leggi i documenti", type="primary", disabled=st.session_state.get("in_lettura", False)):
        st.session_state["in_lettura"] = True
        prog.impara(arch)   # catalogo imparato dai documenti gia' confermati
        barra = st.progress(0.0)
        letti = saltati = 0
        for n, f in enumerate(file, 1):
            barra.progress(n / len(file))
            imp = hashlib.sha1(f.getvalue()).hexdigest()
            # controllo 1 e 2: stesso file o stesso nome -> non si legge (e non si paga)
            gia = None if rileggi else (arch.gia_presente(imp) or arch.stesso_nome(f.name))
            if gia:
                st.write(f"⏭️ **{f.name}**: gia' in archivio (documento {gia}), non riletto.")
                saltati += 1
                continue
            with tempfile.NamedTemporaryFile(suffix=os.path.splitext(f.name)[1], delete=False) as t:
                t.write(f.getbuffer())
            pagine = acquisizione.pagine_da_file(t.name)
            gruppi = acquisizione.raggruppa(pagine, [x.strip() for x in inizio.split(",") if x.strip()] or None)
            for j, doc in enumerate(gruppi, 1):
                # controllo 3: stesso documento riscansionato o con altro nome (confronto visivo, gratis)
                simile = None if rileggi else arch.stesso_documento(doc[0])
                if simile:
                    st.write(f"⏭️ **{f.name}**{'' if j == 1 else f' #{j}'}: e' lo stesso documento gia' in archivio "
                             f"(documento {simile}), non riletto.")
                    saltati += 1
                    continue
                esito = prog.elabora(doc, f.name, tipo_forzato)
                did = arch.aggiungi(f.name if j == 1 else f"{f.name}#{j}", doc, esito, f"{imp}#{j}")
                letti += 1
                k = V.conta(esito["risultato"])
                st.write(f"Documento {did} · {f.name} · **{prog.etichetta(esito['tipo'])}** ({esito['classificazione']}): "
                         f"🟢 {k['verde']} · 🟡 {k['giallo']} · 🔴 {k['rosso']} · ${esito['costo']:.4f}")
        st.session_state["in_lettura"] = False
        st.session_state["caricatore"] = st.session_state.get("caricatore", 0) + 1   # svuota l'elenco dei file caricati
        st.success(f"Fatto: {letti} documenti letti, {saltati} saltati perche' gia' presenti. Vai in Revisione.")

# ------------------------------------------------------------------ Revisione
elif pagina == "Revisione":
    st.header("Revisione")
    solo = st.toggle("Mostra solo i documenti da rivedere", value=True)
    el = arch.elenco()
    if solo:
        el = el[el.stato != "confermato"]
    if el.empty:
        st.info("Nessun documento da rivedere.")
        st.stop()
    scelta = st.selectbox("Documento", el["id"].tolist(),
                          format_func=lambda i: f"{i} · {el.set_index('id').loc[i, 'file']} · {prog.etichetta(el.set_index('id').loc[i, 'tipo'])}"
                                                 f" · 🟡 {el.set_index('id').loc[i, 'gialli']}")
    for a_ in st.session_state.pop("avvisi", []):
        st.warning("Controlla la tua correzione: " + a_)
    d = arch.documento(int(scelta))
    ris = d["risultato"]
    # tipo di documento: l'operatore puo' correggerlo e far rileggere il documento
    c1, c2 = st.columns([3, 1])
    nuovo_tipo = c1.selectbox(f"Tipo di documento (riconosciuto: {d['classificazione'] or '-'})", list(ETICH.values()),
                              index=list(ETICH).index(d["tipo"]) if d["tipo"] in ETICH else 0, key=f"tipo{d['id']}")
    nt = next(t for t, e in ETICH.items() if e == nuovo_tipo)
    with st.popover("🗑️ Elimina questo documento"):
        st.write("Il documento e le sue correzioni vengono cancellati dall'archivio.")
        if st.button("Conferma eliminazione", key=f"elim{d['id']}"):
            arch.elimina(d["id"])
            st.rerun()
    if d["tipo"] is None or nt != d["tipo"]:
        if c2.button("🔄 Leggi come questo tipo", type="primary"):
            arch.rileggi(d["id"], prog.elabora(arch.immagini(d["id"]), d["file"], nt), utente or "operatore")
            st.rerun()
        st.info("Scegli il tipo giusto e premi 'Leggi come questo tipo'.")
        st.stop()
    cfg = prog.tipi[d["tipo"]]
    sx, dx = st.columns([1, 1])
    with sx:
        n = st.radio("Pagina", list(range(1, d["pagine"] + 1)), horizontal=True) if d["pagine"] > 1 else 1
        st.image(Image.open(arch.pagina(d["id"], n)), width="stretch")
    with dx:
        modifiche = []
        auto = [(p, c) for p, c in V.celle(ris) if "letto '" in c["motivo"]]
        if auto:
            with st.expander(f"✨ {len(auto)} correzioni automatiche con il catalogo", expanded=True):
                for p, c in auto:
                    dove = p[1] if p[0] == "campi" else f"riga {p[1] + 1} · {p[2]}"
                    st.caption(f"{ICONA[c['stato']]} **{dove}**: {c['motivo']} → **{c['valore']}**")
        gialli = [(p, c) for p, c in V.celle(ris) if c["stato"] != V.VERDE]
        if gialli:  # elenco esplicito: cosa controllare e perche' (anche le celle della tabella, che si vedono meno)
            with st.expander(f"🟡 {len(gialli)} da controllare", expanded=True):
                for p, c in gialli:
                    dove = p[1] if p[0] == "campi" else f"riga {p[1] + 1} · {p[2]}"
                    st.caption(f"{ICONA[c['stato']]} **{dove}** = `{c['valore']}` — {c['motivo'] or 'da controllare'}")
        with st.form(f"rev{d['id']}"):
            st.subheader("Campi")
            nuovi = {}
            for spec in cfg.campi:
                c = ris["campi"][spec["nome"]]
                aiuto = c["motivo"] + (f" · alternative: {', '.join(map(str, c['alternative']))}" if c["alternative"] else "")
                etich = f"{ICONA[c['stato']]} {spec.get('etichetta', spec['nome'])}"
                w = st.text_area if spec.get("lungo") else st.text_input
                nuovi[spec["nome"]] = w(etich, value="" if c["valore"] is None else str(c["valore"]), help=aiuto or None)
            nuove_righe = []
            if cfg.tabella:
                st.subheader(cfg.tabella.get("etichetta", "Righe"))
                for i, r in enumerate(ris["righe"]):
                    cols = st.columns(len(cfg.tabella["colonne"]) + 1)
                    riga = {}
                    for col, spec in zip(cols, cfg.tabella["colonne"]):
                        c = r.get(spec["nome"]) or {"valore": None, "stato": V.GIALLO, "motivo": "", "alternative": []}
                        aiuto = c["motivo"] + (f" · alternative: {', '.join(map(str, c['alternative']))}" if c["alternative"] else "")
                        riga[spec["nome"]] = col.text_input(f"{ICONA[c['stato']]} {spec.get('etichetta', spec['nome'])} {i + 1}",
                                                            value="" if c["valore"] is None else str(c["valore"]), help=aiuto or None)
                    riga["_elimina"] = cols[-1].checkbox("Elimina", key=f"del{d['id']}_{i}")
                    nuove_righe.append(riga)
                aggiungi = st.number_input("Righe da aggiungere", 0, 20, 0)
            conferma = st.form_submit_button("✅ Conferma documento", type="primary")
            salva = st.form_submit_button("💾 Salva senza confermare")
        if conferma or salva:
            if not utente:
                st.error("Scrivi il nome dell'operatore nella barra a sinistra.")
                st.stop()
            for nome, v in nuovi.items():
                c = ris["campi"][nome]
                v = v.strip() or None
                if str(v) != str(c["valore"]):
                    modifiche.append((nome, c["valore"], v, c.get("colore_lettura", c["stato"])))
                    c.update(valore=v, motivo="corretto da " + utente)
                c["stato"] = V.VERDE if conferma else c["stato"]
            tenute = []
            for i, (r, nr) in enumerate(zip(ris["righe"], nuove_righe)):
                if nr.pop("_elimina"):
                    modifiche.append((f"riga {i + 1}", "presente", "eliminata"))
                    continue
                for nome, v in nr.items():
                    c = r.setdefault(nome, {"valore": None, "stato": V.GIALLO, "motivo": "", "alternative": []})
                    v = v.strip() or None
                    if str(v) != str(c["valore"]):
                        modifiche.append((f"riga {i + 1}.{nome}", c["valore"], v, c.get("colore_lettura", c["stato"])))
                        c.update(valore=v, motivo="corretto da " + utente)
                    c["stato"] = V.VERDE if conferma else c["stato"]
                tenute.append(r)
            if cfg.tabella:
                for _ in range(int(aggiungi)):
                    tenute.append({c["nome"]: {"valore": None, "stato": V.GIALLO, "motivo": "riga aggiunta", "alternative": []}
                                   for c in cfg.tabella["colonne"]})
            ris["righe"] = tenute
            mot = prog.motore(d["tipo"])
            mot.impara(arch.confermati(d["tipo"]))
            avvisi = []
            for m in modifiche:
                nome = m[0].split(".")[-1]
                spec = next((x for x in cfg.campi + (cfg.tabella["colonne"] if cfg.tabella else []) if x["nome"] == nome), None)
                if not spec or V.vuoto(m[2]):
                    continue
                cat = mot.cataloghi.get(spec.get("catalogo") or spec.get("anagrafica") or "")
                if cat is None:
                    cat = mot.cataloghi.get("_appreso:" + nome)
                if cat is not None and cat.voci and V.chiave(m[2]) not in cat.esatte:
                    _, prop, alt = cat.cerca(m[2], 0.6, 0)
                    forse = [x for x in [prop] + alt if x][:3]
                    avvisi.append(f"**{m[0]}** = `{m[2]}` non e' tra i valori conosciuti" + (f" (forse: {', '.join(forse)})" if forse else ""))
            st.session_state["avvisi"] = avvisi
            arch.salva_revisione(d["id"], ris, modifiche, utente, conferma and not aggiungi)
            st.success(f"Salvato ({len(modifiche)} modifiche).")
            st.rerun()

# ------------------------------------------------------------------ Esporta
else:
    st.header("Esporta")
    st.dataframe(arch.elenco(), width="stretch", hide_index=True)
    solo = st.checkbox("Solo documenti confermati", value=True)
    formato = st.radio("Formato", ["Excel (.xlsx)", "CSV"], horizontal=True)
    if st.button("Prepara il file"):
        p = os.path.join(tempfile.gettempdir(), "esportazione." + ("xlsx" if formato.startswith("Excel") else "csv"))
        arch.esporta(p, solo, ETICH)
        st.download_button("Scarica", open(p, "rb").read(), file_name=os.path.basename(p))
    st.subheader("Per la knowledge base")
    st.caption("Un file JSON per ogni documento confermato (formato letto da kb-riparazioni), in un unico zip.")
    if st.button("Prepara lo zip JSON"):
        import shutil
        cart = tempfile.mkdtemp()
        n = arch.esporta_json(os.path.join(cart, "schede"))
        z = shutil.make_archive(os.path.join(cart, "schede_json"), "zip", os.path.join(cart, "schede"))
        st.download_button(f"Scarica ({n} schede)", open(z, "rb").read(), file_name="schede_json.zip")
