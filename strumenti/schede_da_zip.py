"""Estrae alcune schede di validazione (VAL-xxx_p1.jpg, VAL-xxx_p2.jpg...) da uno zip e crea un PDF per scheda.

Uso (dalla cartella docai_pro):
  python strumenti/schede_da_zip.py "C:\\percorso\\kaggle_v2.zip" schede_reali --quante 3
I PDF finiscono nella cartella indicata (es. schede_reali/), da caricare poi nell'app.
I dati restano sul PC: lo script non manda niente in rete.
"""
import argparse
import io
import os
import re
import zipfile

from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zip")
    ap.add_argument("uscita")
    ap.add_argument("--quante", type=int, default=3)
    ap.add_argument("--prefisso", default="VAL-")
    a = ap.parse_args()
    os.makedirs(a.uscita, exist_ok=True)
    z = zipfile.ZipFile(a.zip)
    schede = {}
    for n in z.namelist():
        m = re.search(rf"({re.escape(a.prefisso)}[^/\\]*?)_p(\d+)\.(jpe?g|png)$", n, re.I)
        if m:
            schede.setdefault(m.group(1), []).append((int(m.group(2)), n))
    if not schede:
        print("Nessuna immagine", a.prefisso + "..._pN.jpg trovata nello zip.")
        return
    for nome in sorted(schede)[: a.quante]:
        pagine = [Image.open(io.BytesIO(z.read(f))).convert("RGB") for _, f in sorted(schede[nome])]
        dest = os.path.join(a.uscita, nome + ".pdf")
        pagine[0].save(dest, save_all=True, append_images=pagine[1:])
        print("creato", dest, f"({len(pagine)} pagine)")
    print(f"{min(a.quante, len(schede))} schede create su {len(schede)} disponibili.")


if __name__ == "__main__":
    main()
