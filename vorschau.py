#!/usr/bin/env python3
"""Baut entwurf/vorschau.html: alle Entwürfe als Wochenübersicht zum Freigeben.
   python3 vorschau.py --geplant  ->  Geplant.html: alles, was in queue/ liegt und noch nicht gepostet ist."""
import html
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENTWURF = ROOT / "entwurf"
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
NAMEN = {"feed": "Beitrag", "karussell": "Karussell", "reel": "Reel", "story": "Story"}


def main():
    import sys
    geplant = "--geplant" in sys.argv
    quelle = ROOT / "queue" if geplant else ENTWURF
    erledigt = {}
    if geplant and (ROOT / "state" / "posted.json").exists():
        erledigt = json.loads((ROOT / "state" / "posted.json").read_text(encoding="utf-8"))
    posts = []
    for d in sorted(quelle.glob("*/post.json")):
        if d.parent.name in erledigt:
            continue
        p = json.loads(d.read_text(encoding="utf-8"))
        p["ordner"] = ("queue/" if geplant else "") + d.parent.name
        posts.append(p)
    if not posts:
        print("Keine Entwürfe.")
        return

    tage = {}
    for p in posts:
        tage.setdefault(p["zeit"][:10], []).append(p)

    teile = []
    for tag, liste in tage.items():
        dt = date.fromisoformat(tag)
        teile.append(f'<h2>{TAGE[dt.weekday()]} {dt:%d.%m.%Y} <small>· Quelle {html.escape(liste[0]["quelle"])}</small></h2><div class="reihe">')
        for p in liste:
            medien = ""
            for m in p["medien"]:
                src = f'{p["ordner"]}/{m}'
                if m.endswith(".mp4"):
                    medien += f'<video src="{src}" controls muted loop playsinline></video>'
                else:
                    medien += f'<img src="{src}" loading="lazy">'
            klasse = "scroll" if len(p["medien"]) > 1 else ""
            teile.append(
                f'<article><header><b>{p["zeit"][11:]} Uhr</b> · {NAMEN[p["typ"]]}'
                f'{f" · {len(p["medien"])} Slides" if len(p["medien"]) > 1 else ""}</header>'
                f'<div class="medien {klasse}">{medien}</div>'
                f'<pre>{html.escape(p["caption"])}</pre></article>')
        teile.append("</div>")

    erster, letzter = posts[0]["zeit"][:10], posts[-1]["zeit"][:10]
    seite = f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>{"Geplant" if geplant else "Vorschau"} @menschlichgesagt</title>
<style>
body{{font-family:-apple-system,system-ui,sans-serif;margin:24px;background:#f6f4f1;color:#222}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:28px 0 10px}} small{{color:#888;font-weight:400}}
.reihe{{display:grid;grid-template-columns:repeat(4,minmax(220px,1fr));gap:16px}}
article{{background:#fff;border-radius:10px;padding:12px;box-shadow:0 1px 3px #0001}}
header{{font-size:14px;margin-bottom:8px}}
.medien img,.medien video{{width:100%;border-radius:6px;display:block}}
.medien.scroll{{display:flex;gap:6px;overflow-x:auto;scroll-snap-type:x mandatory}}
.medien.scroll img{{width:85%;flex:none;scroll-snap-align:start}}
pre{{white-space:pre-wrap;font:13px/1.45 -apple-system,system-ui,sans-serif;margin:10px 0 0;color:#333}}
</style></head><body>
<h1>{"Geplant" if geplant else "Vorschau"} @menschlichgesagt</h1>
<p>{len(posts)} Beiträge vom {erster} bis {letzter}. {"Eingeplant – GitHub postet sie zu diesen Zeiten." if geplant else "Noch nichts ist eingeplant – erst nach deinem Ja."}</p>
{''.join(teile)}
</body></html>"""
    out = ROOT / "Geplant.html" if geplant else ENTWURF / "vorschau.html"
    out.write_text(seite, encoding="utf-8")
    print(f"Vorschau: {out}")


if __name__ == "__main__":
    main()
