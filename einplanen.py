#!/usr/bin/env python3
"""Bereitet fertig gerenderte Tage als ENTWURF für den Autopost vor (lokal, nichts wird hochgeladen).

  python3 einplanen.py 2026-12-08 Tag35 Tag36 Tag37   # Tag35 → 08.12., Tag36 → 09.12., …
  python3 einplanen.py 2026-12-08 Tag35 --nur feed,karussell,reel   # Standard: nur feed,karussell

Quelle: ../Woche-NEU/TagNN (auch ../Woche-NEU/Archiv/TagNN), Dateien wie Tag44_Beitrag.png,
Tag44_Karussell_1.png …, Tag44_Reel.mp4 und die passenden *_Caption.txt.
iCloud-Dubletten („… 2.png“) werden ignoriert.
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
QUELLE = ROOT.parent / "Woche-NEU"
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


def schreibe(datum, typ, tag, medien_src, text, warnungen):
    zeit = CONFIG["zeiten"][typ]
    name = f"{datum.isoformat()}_{zeit.replace(':', '')}_{typ}"
    d = ENTWURF / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    medien = []
    for i, src in enumerate(medien_src, 1):
        if src.suffix.lower() == ".mp4":
            ziel = d / "reel.mp4"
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
    warnungen += pruefe_caption(text, f"{tag} {typ}")
    print(f"  {name}  ({len(medien)} Datei(en))")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("start", help="Datum des ersten Tags, z. B. 2026-12-08")
    ap.add_argument("tage", nargs="+", help="Quell-Tage, z. B. Tag35 Tag36")
    ap.add_argument("--nur", default="feed,karussell")  # Reels vorerst nicht (Vivien 04.12.2026: ohne Ton)
    args = ap.parse_args()
    nur = set(args.nur.split(","))
    start = date.fromisoformat(args.start)
    warnungen = []

    for i, tag in enumerate(args.tage):
        datum = start + timedelta(days=i)
        o = finde_tag(tag)
        print(f"{tag} → {datum:%a %d.%m.%Y}")
        if "feed" in nur:
            schreibe(datum, "feed", tag, [o / f"{tag}_Beitrag.png"], caption(o, tag, "Beitrag"), warnungen)
        if "karussell" in nur:
            slides = [p for p in o.glob(f"{tag}_Karussell_*.png") if not DUBLETTE.search(p.name)]
            slides.sort(key=lambda p: int(re.search(r"_(\d+)\.png$", p.name).group(1)))
            if not 2 <= len(slides) <= 20:
                sys.exit(f"{tag}: {len(slides)} Karussell-Slides (erlaubt 2–20).")
            schreibe(datum, "karussell", tag, slides, caption(o, tag, "Karussell"), warnungen)
        if "reel" in nur:
            schreibe(datum, "reel", tag, [o / f"{tag}_Reel.mp4"], caption(o, tag, "Reel"), warnungen)

    for w in warnungen:
        print("WARNUNG:", w)
    subprocess.run([sys.executable, str(ROOT / "vorschau.py")], check=True)


if __name__ == "__main__":
    main()
