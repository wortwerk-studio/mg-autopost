#!/usr/bin/env python3
"""Packt die Entwürfe aus entwurf/ in einen Ordner zum Durchklicken (wie Himmelstakt/Upload-Bereit):

  Menschlichgesagt/Vorschau/
    00_Raster-Vorschau.png            – so sieht das Profil mit diesen Posts aus (neueste oben)
    Tag52_Mo-14.12./
      Tagesplan.txt
      1_09-Uhr_Beitrag/Beitrag.jpg + Beitrag-Caption.txt
      2_12-Uhr_Karussell/Slide_01.jpg … + Karussell-Caption.txt
      3_17-Uhr_Beitrag/…
      4_20-Uhr_Karussell/…

  python3 vorschau_ordner.py

Nur zum Ansehen: Eingeplant und hochgeladen wird weiterhin nur über freigeben.py nach dem Ja zur Freigabe.
Der Ordner Vorschau/ wird bei jedem Lauf komplett neu gebaut.
"""
import json
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
ENTWURF = ROOT / "entwurf"
ZIEL = ROOT.parent / "Vorschau"
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def main():
    posts = []
    for d in sorted(ENTWURF.iterdir()):
        pj = d / "post.json"
        if pj.exists():
            posts.append((d, json.loads(pj.read_text(encoding="utf-8"))))
    if not posts:
        raise SystemExit("Keine Entwürfe in entwurf/.")

    if ZIEL.exists():
        shutil.rmtree(ZIEL)
    ZIEL.mkdir()

    je_tag = defaultdict(list)
    for d, p in posts:
        je_tag[p["zeit"][:10]].append((d, p))

    raster = []
    for datum in sorted(je_tag):
        tag = date.fromisoformat(datum)
        eintraege = sorted(je_tag[datum], key=lambda x: x[1]["zeit"])
        quelle = eintraege[0][1].get("quelle", "")
        tagnr = quelle if quelle.startswith("Tag") else "Tag"
        tordner = ZIEL / f"{tagnr}_{TAGE[tag.weekday()]}-{tag:%d.%m.}"
        tordner.mkdir()
        plan = [f"menschlichgesagt · {tagnr} · {TAGE[tag.weekday()]} {tag:%d.%m.%Y}", ""]
        for i, (d, p) in enumerate(eintraege, 1):
            uhr = p["zeit"][11:16]
            karussell = p.get("typ") == "karussell"
            art = "Karussell" if karussell else "Beitrag"
            pordner = tordner / f"{i}_{uhr[:2]}-Uhr_{art}"
            pordner.mkdir()
            medien = [m for m in p.get("medien", []) if (d / m).suffix.lower() in (".jpg", ".jpeg", ".png")]
            for k, m in enumerate(medien, 1):
                name = f"Slide_{k:02d}" if karussell else "Beitrag"
                shutil.copy2(d / m, pordner / f"{name}{(d / m).suffix.lower()}")
            caption = p.get("caption", "")
            (pordner / f"{art}-Caption.txt").write_text(caption + "\n", encoding="utf-8")
            if medien:
                raster.append((p["zeit"], d / medien[0], karussell))
            zeilen = [z for z in caption.split("\n") if z.strip() and not z.startswith("#")]
            cta = zeilen[-1] if zeilen else ""
            plan.append(f"{uhr}  {art}" + (f" ({len(medien)} Bilder)" if karussell else "")
                        + ("  · KI-Bilder" if p.get("ki_label") else ""))
            plan.append(f"       Aufruf: {cta}")
            plan.append("")
        plan.append("Captions stehen in den Unterordnern (…-Caption.txt).")
        plan.append("Gepostet wird automatisch über das Autopost-Programm, erst nach deinem Ja.")
        (tordner / "Tagesplan.txt").write_text("\n".join(plan) + "\n", encoding="utf-8")

    # Profil-Raster: neueste oben links, 3 Spalten, 4:5
    raster.sort(reverse=True)
    W, H, gap = 360, 450, 6
    reihen = (len(raster) + 2) // 3
    bild = Image.new("RGB", (3 * W + 2 * gap, reihen * H + (reihen - 1) * gap), "white")
    for n, (_, pfad, _k) in enumerate(raster):
        im = Image.open(pfad).convert("RGB").resize((W, H))
        bild.paste(im, ((n % 3) * (W + gap), (n // 3) * (H + gap)))
    bild.save(ZIEL / "00_Raster-Vorschau.png")

    # Alle Captions in einer Datei (zum schnellen Lesen, auch am Handy)
    teile = []
    for d, p in sorted(posts, key=lambda x: x[1]["zeit"]):
        z = p["zeit"]
        t = date.fromisoformat(z[:10])
        art = "Karussell" if p.get("typ") == "karussell" else "Beitrag"
        strich = "━" * 24
        teile.append(f"{strich}\n{TAGE[t.weekday()]} {t:%d.%m.} · {z[11:16]} Uhr · {art}\n{strich}\n\n{p.get('caption', '')}\n")
    (ZIEL / "00_Alle-Captions.txt").write_text("\n".join(teile), encoding="utf-8")

    print(f"{ZIEL} · {len(je_tag)} Tage · {len(posts)} Posts")


if __name__ == "__main__":
    main()
