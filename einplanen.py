#!/usr/bin/env python3
"""Bereitet fertig gerenderte Tage als ENTWURF für den Autopost vor (lokal, nichts wird hochgeladen).

  python3 einplanen.py 2026-12-07 Tag45 Tag46 Tag47   # Tag45 → 07.12., Tag46 → 08.12., …

Zeiten und Typen pro Tag kommen aus config.json → "slots" (seit 22.12.2026: 15 Uhr Beitrag A,
17 Uhr Karussell B, dazu 20 Uhr Reel aus "reel"; vom 04.12. bis 21.12.2026 waren es 09/12/17/20 Uhr ohne Reels).
Quelle: ../2_Fertige-Tage/TagNN (auch ../2_Fertige-Tage/Archiv/TagNN), Dateien je Teil A/B:
TagNN_Beitrag-A.png, TagNN_Karussell-A_1.png …, TagNN_Beitrag-A_Caption.txt, TagNN_Karussell-A_Caption.txt.
Ältere Tage ohne „-A/-B“ (Tag44_Beitrag.png, Tag44_Karussell_1.png) gelten als Teil A.
iCloud-Dubletten („… 2.png“) werden ignoriert.
Story (seit 21.12.2026, config.json → "story"): liegt TagNN_Story.png (1080×1920) oder
TagNN_Story.mp4 im Tagesordner, wird sie zur Story-Zeit eingeplant (ohne Caption).
Reel (seit 21.12.2026, config.json → "reel"): TagNN_Reel.mp4 + TagNN_Reel_Caption.txt → zur Reel-Zeit. Rhythmus jeden
2. Tag ab "erster_tag" – fehlt an einem Story-Tag die Datei, gibt es eine Warnung.
Zwei ältere Tage an einem Datum: „Tag35+Tag36“ → Teil A aus Tag35, Teil B aus Tag36 (dessen Teil A).
Ergebnis: entwurf/<YYYY-MM-DD>_<HHMM>_<typ>/ mit post.json und Medien (JPG/MP4, ASCII-Namen),
danach vorschau.py → entwurf/vorschau.html.  Freigabe: freigeben.py (erst nach Ja).
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
ENTWURF = ROOT / "entwurf"
QUELLE = ROOT.parent / "2_Fertige-Tage"
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
DUBLETTE = re.compile(r" \d+\.(png|mp4|txt)$")


def ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def finde_tag(tag):
    for kandidat in (QUELLE / tag, QUELLE / "Archiv" / tag):
        if kandidat.is_dir():
            return kandidat
    sys.exit(f"Ordner für {tag} nicht gefunden (gesucht in {QUELLE}).")


def caption(ordner, tag, art):
    f = ordner / f"{tag}_{art}_Caption.txt"
    if not f.exists():
        sys.exit(f"Caption fehlt: {f.name}")
    return f.read_text(encoding="utf-8").strip()


def art_name(ordner, tag, art, teil):
    """„Beitrag-A“ usw.; ältere Tage ohne Teil-Suffix gelten als Teil A."""
    neu = f"{art}-{teil}"
    if (ordner / f"{tag}_{neu}_Caption.txt").exists():
        return neu
    if teil == "A" and (ordner / f"{tag}_{art}_Caption.txt").exists():
        return art
    return None


def pruefe_caption(text, wo):
    warn = []
    if len(text) > 2200:
        warn.append(f"{wo}: Caption zu lang ({len(text)} Zeichen, max. 2200)")
    tags = re.findall(r"#\w+", text)
    if len(tags) > 5:
        warn.append(f"{wo}: {len(tags)} Hashtags (Regel: max. 5)")
    return warn


def als_jpg(src, ziel):
    im = Image.open(src).convert("RGB")
    if im.width > 1440:
        im = im.resize((1440, round(im.height * 1440 / im.width)), Image.LANCZOS)
    im.save(ziel, "JPEG", quality=93, optimize=True, progressive=False)
    if ziel.stat().st_size > 8 * 1024 * 1024:
        sys.exit(f"{ziel} ist größer als 8 MB.")


def schreibe(datum, zeit, typ, tag, medien_src, text, warnungen):
    name = f"{datum.isoformat()}_{zeit.replace(':', '')}_{typ}"
    d = ENTWURF / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    medien = []
    for i, src in enumerate(medien_src, 1):
        if src.suffix.lower() == ".mp4":
            ziel = d / ("story.mp4" if typ == "story" else "reel.mp4")
            subprocess.run([ffmpeg(), "-loglevel", "error", "-y", "-i", str(src), "-c", "copy",
                            "-movflags", "+faststart", str(ziel)], check=True)
        else:
            ziel = d / f"{i:02d}.jpg"
            als_jpg(src, ziel)
        medien.append(ziel.name)
    post = {"zeit": f"{datum.isoformat()}T{zeit}", "typ": typ, "quelle": tag,
            "medien": medien, "caption": text}
    (d / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    if typ != "story":
        warnungen += pruefe_caption(text, f"{tag} {typ}")
    print(f"  {name}  ({len(medien)} Datei(en))")


def story(datum, tag, warnungen):
    cfg = CONFIG.get("story")
    if not cfg:
        return
    o = finde_tag(tag)
    dateien = [o / f"{tag}_Story.{e}" for e in ("mp4", "jpg", "png")]  # Video mit Musik zuerst
    vorhanden = [p for p in dateien if p.exists()]
    soll = (datum - date.fromisoformat(cfg["erster_tag"])).days % cfg["rhythmus_tage"] == 0 \
        and datum >= date.fromisoformat(cfg["erster_tag"])
    if not vorhanden:
        if soll:
            warnungen.append(f"{tag} ({datum:%d.%m.}): Story-Tag, aber keine {tag}_Story.png/.mp4")
        return
    if not soll:
        warnungen.append(f"{tag} ({datum:%d.%m.}): Story liegt vor, obwohl kein Story-Tag – wird trotzdem eingeplant")
    src = vorhanden[0]
    if src.suffix.lower() != ".mp4":
        w, h = Image.open(src).size
        if abs(w / h - 9 / 16) > 0.02:
            warnungen.append(f"{tag}: Story ist {w}×{h}, nicht 9:16")
    schreibe(datum, cfg["zeit"], "story", tag, [src], "", warnungen)


def reel(datum, tag, warnungen):
    """Reel mit eingebauter Musik (seit 21.12.2026): TagNN_Reel.mp4 + TagNN_Reel_Caption.txt."""
    cfg = CONFIG.get("reel")
    if not cfg:
        return
    o = finde_tag(tag)
    src = o / f"{tag}_Reel.mp4"
    if not src.exists():
        return
    cap = o / f"{tag}_Reel_Caption.txt"
    if not cap.exists():
        sys.exit(f"Caption fehlt: {cap.name}")
    schreibe(datum, cfg["zeit"], "reel", tag, [src], cap.read_text(encoding="utf-8").strip(), warnungen)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("start", help="Datum des ersten Tags, z. B. 2026-12-08")
    ap.add_argument("tage", nargs="+", help="Quell-Tage, z. B. Tag35 Tag36")
    args = ap.parse_args()
    start = date.fromisoformat(args.start)
    warnungen = []

    for i, eintrag in enumerate(args.tage):
        datum = start + timedelta(days=i)
        teile = eintrag.split("+")
        print(f"{eintrag} → {datum:%a %d.%m.%Y}")
        for slot in CONFIG["slots"]:
            typ, teil, zeit = slot["typ"], slot["teil"], slot["zeit"]
            tag = teile[0]
            if len(teile) == 2 and teil == "B":
                tag, teil = teile[1], "A"
            o = finde_tag(tag)
            art = art_name(o, tag, "Beitrag" if typ == "feed" else "Karussell", teil)
            if art is None:
                warnungen.append(f"{tag}: kein {typ} Teil {teil} gefunden – {zeit} Uhr bleibt leer")
                continue
            if typ == "feed":
                medien = [o / f"{tag}_{art}.png"]
            else:
                medien = [p for p in o.glob(f"{tag}_{art}_*.png") if not DUBLETTE.search(p.name)]
                medien.sort(key=lambda p: int(re.search(r"_(\d+)\.png$", p.name).group(1)))
                if not 2 <= len(medien) <= 20:
                    sys.exit(f"{tag} {art}: {len(medien)} Slides (erlaubt 2–20).")
            schreibe(datum, zeit, typ, tag, medien, caption(o, tag, art), warnungen)
        story(datum, teile[0], warnungen)
        reel(datum, teile[0], warnungen)

    for w in warnungen:
        print("WARNUNG:", w)
    subprocess.run([sys.executable, str(ROOT / "vorschau.py")], check=True)


if __name__ == "__main__":
    main()
