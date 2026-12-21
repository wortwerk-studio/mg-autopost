#!/usr/bin/env python3
"""Packt die Entwürfe aus entwurf/ in einen Ordner zum Durchklicken (wie Himmelstakt/Upload-Bereit):

  Menschlichgesagt/1_Zur-Freigabe/
    00_Raster-Vorschau.png            – so sieht das Profil mit diesen Posts aus (neueste oben)
    Tag52_Mo-14.12./
      Tagesplan.txt
      1_09-Uhr_Beitrag/Beitrag.jpg + Beitrag-Caption.txt
      2_12-Uhr_Karussell/Slide_01.jpg … + Karussell-Caption.txt
      3_17-Uhr_Beitrag/…
      4_20-Uhr_Karussell/…
      (an Story-Tagen zusätzlich x_17-Uhr_Story/Story.jpg – erscheint nicht im Raster)

  python3 vorschau_ordner.py

Nur zum Ansehen: Eingeplant und hochgeladen wird weiterhin nur über freigeben.py nach dem Ja zur Freigabe.
Der Ordner 1_Zur-Freigabe/ wird bei jedem Lauf komplett neu gebaut.
"""
import json
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
ENTWURF = ROOT / "entwurf"
ZIEL = ROOT.parent / "1_Zur-Freigabe"
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def main():
    posts = []
    for d in sorted(ENTWURF.iterdir()):
        pj = d / "post.json"
        if pj.exists():
            posts.append((d, json.loads(pj.read_text(encoding="utf-8"))))
    if ZIEL.exists():
        shutil.rmtree(ZIEL)
    ZIEL.mkdir()
    if not posts:  # alles freigegeben: Ordner leeren, damit nichts Altes nach „offen“ aussieht
        (ZIEL / "Gerade wartet nichts auf deine Freigabe.txt").write_text(
            "Alle Entwürfe sind freigegeben. Der nächste Block erscheint hier, sobald er fertig ist.\n",
            encoding="utf-8")
        print(f"{ZIEL} · nichts offen")
        return

    je_tag = defaultdict(list)
    for d, p in posts:
        je_tag[p["zeit"][:10]].append((d, p))

    raster = []
    for datum in sorted(je_tag):
        tag = date.fromisoformat(datum)
        eintraege = sorted(je_tag[datum], key=lambda x: (x[1]["zeit"], x[1].get("typ") == "story"))
        quelle = eintraege[0][1].get("quelle", "")
        tagnr = quelle if quelle.startswith("Tag") else "Tag"
        tordner = ZIEL / f"{tagnr}_{TAGE[tag.weekday()]}-{tag:%d.%m.}"
        tordner.mkdir()
        plan = [f"menschlichgesagt · {tagnr} · {TAGE[tag.weekday()]} {tag:%d.%m.%Y}", ""]
        for i, (d, p) in enumerate(eintraege, 1):
            uhr = p["zeit"][11:16]
            karussell = p.get("typ") == "karussell"
            story = p.get("typ") == "story"
            reel = p.get("typ") == "reel"
            art = "Karussell" if karussell else "Story" if story else "Reel" if reel else "Beitrag"
            pordner = tordner / f"{i}_{uhr[:2]}-Uhr_{art}"
            pordner.mkdir()
            medien = [m for m in p.get("medien", []) if (d / m).suffix.lower() in (".jpg", ".jpeg", ".png", ".mp4")]
            for k, m in enumerate(medien, 1):
                name = f"Slide_{k:02d}" if karussell else art
                shutil.copy2(d / m, pordner / f"{name}{(d / m).suffix.lower()}")
            if story:
                plan.append(f"{uhr}  Story" + (" als Video mit Musik" if any(m.lower().endswith(".mp4") for m in medien) else "")
                            + " (nur Instagram, ohne Caption, 24 Std. sichtbar)")
                plan.append("")
                continue
            if reel and medien:  # Titelbild fürs Raster = Bild bei 3 Sek. (wie thumb_offset in autopost.py)
                import imageio_ffmpeg, subprocess
                titel = pordner / "Reel-Titelbild.jpg"
                subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-ss", "3", "-i",
                                str(d / medien[0]), "-frames:v", "1", str(titel)], check=False)
                if titel.exists():
                    raster.append((p["zeit"], titel, False))
            medien = [m for m in medien if not m.lower().endswith(".mp4")]
            caption = p.get("caption", "")
            (pordner / f"{art}-Caption.txt").write_text(caption + "\n", encoding="utf-8")
            if medien:
                raster.append((p["zeit"], d / medien[0], karussell))
            zeilen = [z for z in caption.split("\n") if z.strip() and not z.startswith("#") and " | " not in z]  # Suchbegriff-Zeile ist kein Aufruf
            cta = zeilen[-1] if zeilen else ""
            plan.append(f"{uhr}  {art}" + (f" ({len(medien)} Bilder)" if karussell else "")
                        + ("  · Video mit Musik, auch auf Facebook" if reel else "")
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
    if reihen:  # nur Storys im Entwurf → kein Raster
        bild = Image.new("RGB", (3 * W + 2 * gap, reihen * H + (reihen - 1) * gap), "white")
        for n, (_, pfad, _k) in enumerate(raster):
            im = Image.open(pfad).convert("RGB")
            if im.height / im.width > 1.4:  # Reel 9:16 → im Raster mittig 4:5 beschnitten
                h = round(im.width * 5 / 4); o = (im.height - h) // 2
                im = im.crop((0, o, im.width, o + h))
            im = im.resize((W, H))
            bild.paste(im, ((n % 3) * (W + gap), (n // 3) * (H + gap)))
        bild.save(ZIEL / "00_Raster-Vorschau.png")

    # Alle Captions in einer Datei (zum schnellen Lesen, auch am Handy)
    teile = []
    for d, p in sorted(posts, key=lambda x: x[1]["zeit"]):
        if p.get("typ") == "story":
            continue
        z = p["zeit"]
        t = date.fromisoformat(z[:10])
        art = {"karussell": "Karussell", "reel": "Reel"}.get(p.get("typ"), "Beitrag")
        strich = "━" * 24
        teile.append(f"{strich}\n{TAGE[t.weekday()]} {t:%d.%m.} · {z[11:16]} Uhr · {art}\n{strich}\n\n{p.get('caption', '')}\n")
    if teile:
        (ZIEL / "00_Alle-Captions.txt").write_text("\n".join(teile), encoding="utf-8")

    print(f"{ZIEL} · {len(je_tag)} Tage · {len(posts)} Posts")


if __name__ == "__main__":
    main()
