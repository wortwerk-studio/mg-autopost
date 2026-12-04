#!/usr/bin/env python3
"""Veröffentlicht freigegebene Beiträge aus queue/ über die Instagram-Schnittstelle.

Läuft in GitHub Actions (siehe .github/workflows/). Pro Lauf wird höchstens
EIN fälliger Beitrag veröffentlicht. Der Stand steht in state/posted.json.

  python3 autopost.py run                      # fälligen Beitrag posten (braucht IG_TOKEN)
  python3 autopost.py run --dry-run [--now 2026-12-08T12:10]
  python3 autopost.py refresh-token            # Schlüssel verlängern (braucht IG_TOKEN, GH_SECRETS_TOKEN)
  python3 autopost.py check                    # Schlüssel und Konto prüfen
"""
import argparse
import base64
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
QUEUE = ROOT / "queue"
STATE = ROOT / "state" / "posted.json"
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TZ = ZoneInfo(CONFIG["zeitzone"])
IG_HOST = "https://graph.instagram.com"
FB_HOST = "https://graph.facebook.com"


class ApiFehler(Exception):
    pass


# ---------------------------------------------------------------- Hilfen

def base_url():
    return f"https://{CONFIG['github_user'].lower()}.github.io/{CONFIG['repo']}"


def media_url(ordner, datei):
    return f"{base_url()}/queue/{ordner}/{datei}"


def lade_state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {}


def speichere_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                     encoding="utf-8")


def lade_posts():
    posts = []
    if not QUEUE.exists():
        return posts
    for d in sorted(QUEUE.iterdir()):
        pj = d / "post.json"
        if d.is_dir() and pj.exists():
            p = json.loads(pj.read_text(encoding="utf-8"))
            p["ordner"] = d.name
            p["zeitpunkt"] = datetime.fromisoformat(p["zeit"]).replace(tzinfo=TZ)
            posts.append(p)
    posts.sort(key=lambda p: p["zeitpunkt"])
    return posts


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- Schnittstelle

def _pruefe(r):
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", {}) if isinstance(data, dict) else {}
        # Nur die Fehlermeldung ausgeben, nie die URL (könnte den Schlüssel enthalten).
        raise ApiFehler(f"HTTP {r.status_code}: {err.get('message', r.text[:300])} "
                        f"(code {err.get('code')}, subcode {err.get('error_subcode')})")
    return data


def lies_token():
    """Liest IG_TOKEN und entfernt Leerzeichen, Zeilenumbrüche und Anführungszeichen
    (passiert leicht beim Einfügen). Gibt nie den Schlüssel selbst aus."""
    roh = os.environ.get("IG_TOKEN") or ""
    token = roh.strip().strip('"').strip("'").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def token_art(token):
    if token.startswith("IG"):
        return "instagram"
    if token.startswith("EAA"):
        return "facebook"
    return "unbekannt"


class Instagram:
    """Spricht graph.instagram.com (Schlüssel aus „Instagram-Login“, beginnt mit IG…) oder
    graph.facebook.com (Schlüssel aus „Facebook-Login“, beginnt mit EAA…)."""

    def __init__(self, token):
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"
        self.token = token
        self.art = token_art(token)
        host = FB_HOST if self.art == "facebook" else IG_HOST
        self.api = f"{host}/{CONFIG['api_version']}"

    def get(self, pfad, **params):
        return _pruefe(self.s.get(f"{self.api}/{pfad}", params=params, timeout=60))

    def post(self, pfad, **params):
        return _pruefe(self.s.post(f"{self.api}/{pfad}", data=params, timeout=120))

    def _pruefe_name(self, name):
        if name != CONFIG["instagram_username"]:
            raise ApiFehler(f"Falsches Konto verbunden: @{name} "
                            f"statt @{CONFIG['instagram_username']}. Abbruch.")

    def konto(self):
        if self.art != "facebook":
            me = self.get("me", fields="user_id,username")
            self._pruefe_name(me.get("username"))
            return me.get("user_id") or me["id"]
        # Facebook-Schlüssel: Instagram-Konto über die verknüpfte Facebook-Seite finden
        feld = "instagram_business_account{id,username}"
        kandidaten = []
        try:
            kandidaten = [a.get("instagram_business_account") for a in
                          self.get("me/accounts", fields=feld, limit=100).get("data", [])]
        except ApiFehler:
            pass
        if not any(kandidaten):
            try:  # Seiten-Schlüssel: „me“ ist die Seite selbst
                kandidaten = [self.get("me", fields=feld).get("instagram_business_account")]
            except ApiFehler:
                pass
        for k in kandidaten:
            if k and k.get("username") == CONFIG["instagram_username"]:
                return k["id"]
        if CONFIG.get("instagram_user_id"):  # Systemnutzer-Schlüssel: Konto direkt abfragen
            try:
                k = self.get(CONFIG["instagram_user_id"], fields="id,username")
                self._pruefe_name(k.get("username"))
                return k["id"]
            except ApiFehler as e:
                kandidaten.append(None)
                letzter = e
        else:
            letzter = None
        namen = [f"@{k.get('username')}" for k in kandidaten if k]
        raise ApiFehler("Facebook-Schlüssel erkannt, aber kein Zugriff auf "
                        f"@{CONFIG['instagram_username']} (gefunden: {', '.join(namen) or 'keins'}"
                        f"{'; direkt: ' + str(letzter) if letzter else ''}).")

    def warte_fertig(self, container_id, max_sek=300):
        start = time.time()
        while True:
            st = self.get(container_id, fields="status_code,status").get("status_code")
            if st == "FINISHED":
                return
            if st in ("ERROR", "EXPIRED"):
                info = self.get(container_id, fields="status")
                raise ApiFehler(f"Container {container_id}: {st} – {info.get('status')}")
            if time.time() - start > max_sek:
                raise ApiFehler(f"Container {container_id} nach {max_sek}s nicht fertig ({st})")
            time.sleep(10)

    def letzte_captions(self, ig_id):
        data = self.get(f"{ig_id}/media", fields="caption,timestamp", limit=15).get("data", [])
        return {(m.get("caption") or "").strip() for m in data}

    def veroeffentliche(self, ig_id, post):
        o, typ, cap = post["ordner"], post["typ"], post["caption"]
        if typ == "feed":
            c = self.post(f"{ig_id}/media", image_url=media_url(o, post["medien"][0]),
                          caption=cap)["id"]
        elif typ == "karussell":
            kinder = []
            for datei in post["medien"]:
                k = self.post(f"{ig_id}/media", image_url=media_url(o, datei),
                              is_carousel_item="true")["id"]
                kinder.append(k)
            for k in kinder:
                self.warte_fertig(k, max_sek=120)
            c = self.post(f"{ig_id}/media", media_type="CAROUSEL",
                          children=",".join(kinder), caption=cap)["id"]
        elif typ == "reel":
            c = self.post(f"{ig_id}/media", media_type="REELS",
                          video_url=media_url(o, post["medien"][0]),
                          caption=cap, share_to_feed="true")["id"]
        else:
            raise ApiFehler(f"Unbekannter Typ {typ}")
        self.warte_fertig(c, max_sek=420 if typ == "reel" else 180)
        media_id = self.post(f"{ig_id}/media_publish", creation_id=c)["id"]
        try:
            link = self.get(media_id, fields="permalink").get("permalink")
        except ApiFehler:
            link = None
        return media_id, link


# ---------------------------------------------------------------- Befehle

def url_erreichbar(url):
    try:
        r = requests.head(url, timeout=30, allow_redirects=True)
        return r.status_code == 200
    except requests.RequestException:
        return False


def cmd_run(args):
    jetzt = (datetime.fromisoformat(args.now).replace(tzinfo=TZ) if args.now
             else datetime.now(TZ))
    state = lade_state()
    max_spaet = timedelta(hours=CONFIG["max_verspaetung_stunden"])
    faellig = None
    geaendert = False
    for p in lade_posts():
        if p["ordner"] in state:
            continue
        if p["zeitpunkt"] > jetzt:
            break
        if jetzt - p["zeitpunkt"] > max_spaet:
            log(f"VERPASST: {p['ordner']} (fällig {p['zeitpunkt']:%d.%m. %H:%M}) – wird nicht nachgeholt.")
            state[p["ordner"]] = {"status": "verpasst", "notiert": jetzt.isoformat(timespec="minutes")}
            geaendert = True
            continue
        faellig = p
        break

    if faellig is None:
        log(f"{jetzt:%d.%m. %H:%M}: nichts fällig.")
        if geaendert and not args.dry_run:
            speichere_state(state)
        return 0

    p = faellig
    log(f"Fällig: {p['ordner']} ({p['typ']}, {len(p['medien'])} Datei(en), Quelle {p.get('quelle')})")
    urls = [media_url(p["ordner"], m) for m in p["medien"]]
    if args.dry_run:
        for u in urls:
            log(f"  würde laden: {u}")
        log("  Caption: " + p["caption"].replace("\n", " ⏎ ")[:200])
        return 0

    fehlend = [u for u in urls if not url_erreichbar(u)]
    if fehlend:
        log(f"Dateien noch nicht öffentlich erreichbar (GitHub Pages baut evtl. noch): {fehlend[0]}")
        log("Nächster Lauf versucht es erneut.")
        if geaendert:
            speichere_state(state)
        return 0

    token = lies_token()
    if not token:
        log("FEHLER: IG_TOKEN fehlt.")
        return 1
    ig = Instagram(token)
    ig_id = ig.konto()

    # Schutz gegen Doppelposts (z. B. wenn der letzte Stand nicht gespeichert wurde)
    if p["caption"].strip() in ig.letzte_captions(ig_id):
        log("Gleiche Caption ist schon online – als veröffentlicht vermerkt, nicht erneut gepostet.")
        state[p["ordner"]] = {"status": "schon_online", "notiert": jetzt.isoformat(timespec="minutes")}
        speichere_state(state)
        return 0

    try:
        media_id, link = ig.veroeffentliche(ig_id, p)
    except ApiFehler as e:
        log(f"FEHLER beim Veröffentlichen von {p['ordner']}: {e}")
        n = state.get("_fehlversuche", {}).get(p["ordner"], 0) + 1
        state.setdefault("_fehlversuche", {})[p["ordner"]] = n
        if n >= 3:
            state[p["ordner"]] = {"status": "fehler", "meldung": str(e)[:300],
                                  "notiert": jetzt.isoformat(timespec="minutes")}
        speichere_state(state)
        return 1

    state[p["ordner"]] = {"status": "veroeffentlicht", "media_id": media_id, "link": link,
                          "gepostet": datetime.now(TZ).isoformat(timespec="minutes")}
    state.get("_fehlversuche", {}).pop(p["ordner"], None)
    speichere_state(state)
    log(f"Veröffentlicht: {p['ordner']} → {link or media_id}")
    return 0


def cmd_check(args):
    token = lies_token()
    if not token:
        log("FEHLER: IG_TOKEN fehlt.")
        return 1
    roh = os.environ.get("IG_TOKEN") or ""
    log(f"Schlüssel: Art {token_art(token)}, {len(token)} Zeichen"
        f"{', Leerzeichen/Anführungszeichen entfernt' if roh != token else ''}.")
    ig = Instagram(token)
    ig_id = ig.konto()
    lim = ig.get(f"{ig_id}/content_publishing_limit", fields="quota_usage,config")
    log(f"Verbunden mit @{CONFIG['instagram_username']} (ID {ig_id}). Limit: {json.dumps(lim.get('data', lim))}")
    return 0


def cmd_refresh(args):
    token = lies_token()
    gh = os.environ.get("GH_SECRETS_TOKEN")
    if not token:
        log("FEHLER: IG_TOKEN fehlt.")
        return 1
    if token_art(token) == "facebook":
        log("Hinweis: Facebook-Schlüssel – automatische Verlängerung nur für Instagram-Schlüssel.")
        return 0
    if not gh:
        log("Hinweis: GH_SECRETS_TOKEN fehlt – Schlüssel wird nicht automatisch verlängert "
            "(der Instagram-Schlüssel gilt 60 Tage ab Erstellung).")
        return 0
    r = requests.get("https://graph.instagram.com/refresh_access_token",
                     params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=60)
    neu = _pruefe(r)
    neuer_token = neu["access_token"]
    tage = int(neu.get("expires_in", 0)) // 86400

    from nacl import encoding, public  # nur hier gebraucht
    repo = f"{CONFIG['github_user']}/{CONFIG['repo']}"
    h = {"Authorization": f"Bearer {gh}", "Accept": "application/vnd.github+json"}
    key = requests.get(f"https://api.github.com/repos/{repo}/actions/secrets/public-key",
                       headers=h, timeout=30)
    key.raise_for_status()
    k = key.json()
    box = public.SealedBox(public.PublicKey(k["key"].encode(), encoding.Base64Encoder()))
    wert = base64.b64encode(box.encrypt(neuer_token.encode())).decode()
    r = requests.put(f"https://api.github.com/repos/{repo}/actions/secrets/IG_TOKEN", headers=h,
                     json={"encrypted_value": wert, "key_id": k["key_id"]}, timeout=30)
    if r.status_code not in (201, 204):
        log(f"FEHLER: Schlüssel konnte nicht gespeichert werden (HTTP {r.status_code}).")
        return 1
    log(f"Instagram-Schlüssel verlängert, gültig für weitere {tage} Tage.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--now", help="Zeit simulieren, z. B. 2026-12-08T12:10")
    sub.add_parser("check")
    sub.add_parser("refresh-token")
    args = ap.parse_args()
    try:
        return {"run": cmd_run, "check": cmd_check, "refresh-token": cmd_refresh}[args.cmd](args)
    except ApiFehler as e:
        log(f"FEHLER: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
