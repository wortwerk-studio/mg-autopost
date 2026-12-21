#!/usr/bin/env python3
"""Gibt die Entwürfe frei: entwurf/* → queue/, dann commit + push zu GitHub.

NUR ausführen, nachdem die Vorschau gesehen und freigegeben wurde.
Ab dem Push veröffentlicht GitHub die Beiträge zu den eingetragenen Zeiten.

  python3 freigeben.py            # alle Entwürfe
  python3 freigeben.py --bis 2026-12-14
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENTWURF = ROOT / "entwurf"
QUEUE = ROOT / "queue"


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, text=True,
                          capture_output=True).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bis", help="nur Entwürfe bis einschließlich diesem Datum")
    args = ap.parse_args()

    if not (ROOT / ".git").exists():
        sys.exit("Autopost ist noch nicht mit GitHub verbunden (siehe ANLEITUNG.md, Schritt 4).")

    ordner = sorted(d for d in ENTWURF.iterdir() if (d / "post.json").exists())
    if args.bis:
        ordner = [d for d in ordner if d.name[:10] <= args.bis]
    if not ordner:
        sys.exit("Keine Entwürfe zum Freigeben.")

    QUEUE.mkdir(exist_ok=True)
    for d in ordner:
        ziel = QUEUE / d.name
        if ziel.exists():
            sys.exit(f"{d.name} liegt schon in queue/ – bitte prüfen.")
        shutil.move(str(d), ziel)
        print("freigegeben:", d.name, "·", json.loads((ziel / "post.json").read_text())["quelle"])

    # Freigabe-Ordner (1_Zur-Freigabe) neu bauen: zeigt danach nur noch, was noch offen ist
    subprocess.run([sys.executable, str(ROOT / "vorschau_ordner.py")], check=False)

    git("add", "queue")
    git("commit", "-m", f"Freigabe {ordner[0].name[:10]} bis {ordner[-1].name[:10]}")
    git("pull", "--rebase", "--quiet")
    try:
        subprocess.run(["git", "-C", str(ROOT), "push", "--quiet"], check=True, text=True,
                       capture_output=True, env={**__import__("os").environ, "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.CalledProcessError:
        print("Commit ist fertig, aber der Push braucht GitHub Desktop "
              "(Repository mg-autopost → „Push origin“). Erst danach ist die Freigabe online.")
        return
    print("Hochgeladen. GitHub veröffentlicht die Beiträge zu den eingetragenen Zeiten.")


if __name__ == "__main__":
    main()
