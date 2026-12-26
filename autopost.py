#!/usr/bin/env python3
"""Veröffentlicht freigegebene Beiträge aus queue/ über die Instagram-Schnittstelle.

Läuft in GitHub Actions (siehe .github/workflows/). Pro Lauf werden alle fälligen Beiträge
veröffentlicht (höchstens MAX_PRO_LAUF), der älteste zuerst; bei gleicher Uhrzeit kommt die
Story nach dem Beitrag. Ein Fehler bei einem Beitrag hält die übrigen nicht auf.
Der Stand steht in state/posted.json.

Typen: feed (Bild), karussell, reel, story (Bild oder Video im Hochformat 9:16, ohne Caption,
ohne Sticker/Musik – das kann die Schnittstelle nicht; wird nicht auf Facebook mitgepostet).

  python3 autopost.py run                      # fälligen Beitrag posten (braucht IG_TOKEN)
  python3 autopost.py run --dry-run [--now 2026-12-08T12:10]
  python3 autopost.py refresh-token            # Schlüssel verlängern (braucht IG_TOKEN, GH_SECRETS_TOKEN)
  python3 autopost.py check                    # Schlüssel und Konto prüfen

Facebook: Jeder Beitrag wird zusätzlich auf der mit Instagram verknüpften Facebook-Seite
gepostet, wenn ein Facebook-Schlüssel (EAA…, Recht pages_manage_posts) da ist – aus dem
Secret FB_TOKEN, sonst aus IG_TOKEN, falls das schon ein Facebook-Schlüssel ist.
Klappt Facebook nicht, bleibt der Instagram-Post trotzdem stehen (nur Warnung im Log).
"""
import argparse
import base64
import json
import os
import subprocess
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
MAX_PRO_LAUF = 3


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


def mische_state(fremd, eigen):
    """Zwei Stände zusammenführen (z. B. GitHub-Stand + Stand dieses Laufs). Nichts geht
    verloren; „veröffentlicht“ gewinnt immer, damit nie etwas doppelt gepostet wird."""
    neu = dict(fremd)
    for k, v in eigen.items():
        if k == "_fehlversuche":
            fv = dict(neu.get("_fehlversuche", {}))
            for o, n in v.items():
                fv[o] = max(n, fv.get(o, 0))
            neu["_fehlversuche"] = fv
        elif k not in neu:
            neu[k] = v
        elif v.get("status") == "veroeffentlicht" and neu[k].get("status") != "veroeffentlicht":
            neu[k] = v
    fv = {o: n for o, n in neu.get("_fehlversuche", {}).items() if o not in neu}
    if fv:
        neu["_fehlversuche"] = fv
    else:
        neu.pop("_fehlversuche", None)
    return neu


def stand_abgleichen(state):
    """Auf GitHub: den neuesten Stand von main holen und einmischen. Grund (26.12.2026): Ein
    Lauf, der während eines anderen wartenden Laufs gestartet wurde, kannte dessen Posts nicht
    und hat die 17-Uhr-Story doppelt gepostet (Storys haben keine Caption-Prüfung)."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return state
    try:
        subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=ROOT, check=True, timeout=60)
        roh = subprocess.run(["git", "show", "origin/main:state/posted.json"], cwd=ROOT,
                             check=True, timeout=30, capture_output=True, text=True).stdout
        neu = mische_state(json.loads(roh), state)
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        log(f"Hinweis: neuester Stand von GitHub nicht lesbar ({e}) – arbeite mit dem lokalen.")
        return state
    if neu != state:
        log("Stand mit dem neuesten GitHub-Stand abgeglichen.")
        speichere_state(neu)
    return neu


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
    posts.sort(key=lambda p: (p["zeitpunkt"], p.get("typ") == "story"))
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


def lies_fb_token():
    """Facebook-Schlüssel für die Seite: FB_TOKEN, sonst IG_TOKEN, wenn es ein EAA-Schlüssel ist."""
    roh = os.environ.get("FB_TOKEN") or ""
    token = roh.strip().strip('"').strip("'").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if token:
        return token
    ig = lies_token()
    return ig if token_art(ig) == "facebook" else ""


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

    def story_schon_online(self, ig_id, zeitpunkt):
        """True, wenn seit kurz vor dem geplanten Zeitpunkt schon eine Story online ist
        (zweiter Schutz gegen doppelte Storys). Fehler der Abfrage blockieren nichts."""
        try:
            data = self.get(f"{ig_id}/stories", fields="id,timestamp", limit=25).get("data", [])
        except (ApiFehler, requests.RequestException) as e:
            log(f"Hinweis: aktuelle Storys nicht abfragbar ({e}) – poste trotzdem.")
            return False
        grenze = zeitpunkt - timedelta(minutes=10)
        for m in data:
            try:
                ts = datetime.strptime(m.get("timestamp", ""), "%Y-%m-%dT%H:%M:%S%z")
            except ValueError:
                continue
            if ts >= grenze:
                return True
        return False

    def letzte_captions(self, ig_id):
        data = self.get(f"{ig_id}/media", fields="caption,timestamp", limit=15).get("data", [])
        return {(m.get("caption") or "").strip() for m in data}

    def _container(self, ig_id, ki, **params):
        """Haupt-Container anlegen. ki=True setzt Instagrams KI-Kennzeichnung („KI-Info“,
        Parameter is_ai_generated, nur am Haupt-/Karussell-Container, nie an Karussell-Kindern).
        Lehnt Instagram den Parameter ab, wird ohne ihn erneut versucht, damit der Beitrag
        trotzdem erscheint (Hinweis im Log)."""
        if ki:
            try:
                return self.post(f"{ig_id}/media", is_ai_generated="true", **params)["id"]
            except ApiFehler as e:
                log(f"KI-Kennzeichnung abgelehnt ({e}) – poste ohne Kennzeichnung")
        return self.post(f"{ig_id}/media", **params)["id"]

    def veroeffentliche(self, ig_id, post):
        o, typ, cap = post["ordner"], post["typ"], post["caption"]
        ki = bool(post.get("ki_label"))
        if typ == "feed":
            c = self._container(ig_id, ki, image_url=media_url(o, post["medien"][0]),
                                caption=cap)
        elif typ == "karussell":
            kinder = []
            for datei in post["medien"]:
                k = self.post(f"{ig_id}/media", image_url=media_url(o, datei),
                              is_carousel_item="true")["id"]
                kinder.append(k)
            for k in kinder:
                self.warte_fertig(k, max_sek=120)
            c = self._container(ig_id, ki, media_type="CAROUSEL",
                                children=",".join(kinder), caption=cap)
        elif typ == "reel":
            c = self._container(ig_id, ki, media_type="REELS",
                                video_url=media_url(o, post["medien"][0]),
                                caption=cap, share_to_feed="true",
                                thumb_offset="3000")  # Titelbild mit Text, nicht das schwarze erste Bild
        elif typ == "story":
            datei = post["medien"][0]
            quelle = ({"video_url": media_url(o, datei)} if datei.lower().endswith(".mp4")
                      else {"image_url": media_url(o, datei)})
            c = self.post(f"{ig_id}/media", media_type="STORIES", **quelle)["id"]
        else:
            raise ApiFehler(f"Unbekannter Typ {typ}")
        video = typ == "reel" or (typ == "story" and post["medien"][0].lower().endswith(".mp4"))
        self.warte_fertig(c, max_sek=420 if video else 180)
        media_id = self.post(f"{ig_id}/media_publish", creation_id=c)["id"]
        try:
            link = self.get(media_id, fields="permalink").get("permalink")
        except ApiFehler:
            link = None
        return media_id, link


class Facebook:
    """Postet auf die Facebook-Seite, die mit @menschlichgesagt verknüpft ist."""

    def __init__(self, token):
        self.api = f"{FB_HOST}/{CONFIG['api_version']}"
        self.seite_id, self.seite_name, self.seite_token = self._seite(token)

    def _get(self, pfad, token, **params):
        r = requests.get(f"{self.api}/{pfad}", params=params, timeout=60,
                         headers={"Authorization": f"Bearer {token}"})
        return _pruefe(r)

    def _post(self, pfad, **params):
        r = requests.post(f"{self.api}/{pfad}", data=params, timeout=300,
                          headers={"Authorization": f"Bearer {self.seite_token}"})
        return _pruefe(r)

    def _seite(self, token):
        meldungen = []
        pid = CONFIG.get("facebook_page_id")
        if pid:  # Seite direkt abfragen – klappt auch mit Systemnutzern, die nur „Inhalte“ dürfen
            try:
                s = self._get(str(pid), token, fields="id,name,access_token")
                if s.get("access_token"):
                    return s["id"], s.get("name"), s["access_token"]
                meldungen.append(f"Seite {pid}: kein Seiten-Schlüssel erhalten")
            except ApiFehler as e:
                meldungen.append(f"Seite {pid}: {e}")
        try:  # Nutzer- oder Systemnutzer-Schlüssel: Seiten auflisten
            daten = self._get("me/accounts", token, fields="id,name,access_token", limit=100).get("data", [])
            for s in daten:
                if (str(s.get("id")) == str(pid) if pid else True) and s.get("access_token"):
                    if pid or len(daten) == 1:
                        return s["id"], s.get("name"), s["access_token"]
            meldungen.append(f"me/accounts: {len(daten)} Seite(n), keine passende")
        except ApiFehler as e:
            meldungen.append(f"me/accounts: {e}")
        raise ApiFehler("Keine Facebook-Seite zum Posten gefunden – " + " | ".join(meldungen))

    def veroeffentliche(self, post):
        o, typ, cap = post["ordner"], post["typ"], post["caption"]
        if typ == "feed":
            r = self._post(f"{self.seite_id}/photos", url=media_url(o, post["medien"][0]),
                           message=cap, published="true")
            pid = r.get("post_id") or r["id"]
        elif typ == "karussell":
            fotos = [self._post(f"{self.seite_id}/photos", url=media_url(o, d),
                                published="false")["id"] for d in post["medien"]]
            felder = {f"attached_media[{i}]": json.dumps({"media_fbid": f})
                      for i, f in enumerate(fotos)}
            pid = self._post(f"{self.seite_id}/feed", message=cap, **felder)["id"]
        elif typ == "reel":
            pid = self._post(f"{self.seite_id}/videos", file_url=media_url(o, post["medien"][0]),
                             description=cap)["id"]
        else:
            raise ApiFehler(f"Unbekannter Typ {typ}")
        return pid, f"https://www.facebook.com/{pid}"


def facebook_mitposten(p, eintrag):
    """Nach erfolgreichem Instagram-Post auch auf Facebook posten. Fehler nur als Warnung."""
    if not CONFIG.get("facebook_mitposten"):
        return  # Schalter in config.json – erst nach Viviens Ja auf true
    if p.get("typ") == "story":
        eintrag["facebook"] = "story_nur_instagram"
        return  # Storys nur auf Instagram
    token = lies_fb_token()
    if not token:
        log("Hinweis: kein Facebook-Schlüssel (FB_TOKEN) – nur auf Instagram gepostet.")
        eintrag["facebook"] = "kein_schluessel"
        return
    try:
        fb = Facebook(token)
        pid, link = fb.veroeffentliche(p)
        eintrag["facebook"] = link
        log(f"Auch auf Facebook ({fb.seite_name}): {link}")
    except Exception as e:  # Instagram ist schon gepostet – Facebook darf den Lauf nie abbrechen
        eintrag["facebook"] = "fehler"
        eintrag["facebook_meldung"] = str(e)[:300]
        log(f"WARNUNG: Instagram ok, aber Facebook fehlgeschlagen: {e}")


# ---------------------------------------------------------------- Befehle

def url_erreichbar(url):
    try:
        r = requests.head(url, timeout=30, allow_redirects=True)
        return r.status_code == 200
    except requests.RequestException:
        return False


def naechster_termin():
    """Zeitpunkt des nächsten noch nicht geposteten Beitrags in der Zukunft (oder None)."""
    state, jetzt = lade_state(), datetime.now(TZ)
    for p in lade_posts():
        if p["ordner"] not in state and p["zeitpunkt"] > jetzt:
            return p["zeitpunkt"]
    return None


def cmd_run(args):
    """Ein Lauf. Auf GitHub wartet er danach bis zum nächsten Beitrag, wenn der höchstens
    WARTEN_MAX_MINUTEN entfernt ist (seit 21.12.2026: so postet der 12-Uhr-Wecker von cron-job.org
    den 15-Uhr-Beitrag pünktlich, ohne eigenen Wecker um 15:01)."""
    start = datetime.now(TZ)
    rc = ein_lauf(args)
    if args.dry_run or args.now or not os.environ.get("GITHUB_ACTIONS"):
        return rc
    while True:
        naechster = naechster_termin()
        if not naechster:
            return rc
        warte = (naechster - datetime.now(TZ)).total_seconds()
        if (naechster - start).total_seconds() > CONFIG.get("warten_max_minuten", 0) * 60:
            return rc  # gesamte Wartezeit pro Lauf begrenzt (Zeitlimit des GitHub-Jobs)
        log(f"Nächster Beitrag um {naechster:%H:%M} – dieser Lauf wartet {max(0, warte) / 60:.0f} Min. und postet ihn dann.")
        time.sleep(max(0, warte) + 30)
        rc = ein_lauf(args) or rc


def ein_lauf(args):
    jetzt = (datetime.fromisoformat(args.now).replace(tzinfo=TZ) if args.now
             else datetime.now(TZ))
    state = lade_state()
    if not args.dry_run:
        state = stand_abgleichen(state)
    max_spaet = timedelta(hours=CONFIG["max_verspaetung_stunden"])
    faellig = []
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
        faellig.append(p)

    if not faellig:
        log(f"{jetzt:%d.%m. %H:%M}: nichts fällig.")
        if geaendert and not args.dry_run:
            speichere_state(state)
        return 0
    if len(faellig) > MAX_PRO_LAUF:
        log(f"{len(faellig)} Beiträge fällig – dieser Lauf postet die ersten {MAX_PRO_LAUF}, "
            "der Rest kommt im nächsten Lauf.")
        faellig = faellig[:MAX_PRO_LAUF]

    if args.dry_run:
        for p in faellig:
            log(f"Fällig: {p['ordner']} ({p['typ']}, {len(p['medien'])} Datei(en), Quelle {p.get('quelle')})")
            for m in p["medien"]:
                log(f"  würde laden: {media_url(p['ordner'], m)}")
            if p["typ"] != "story":
                log("  Caption: " + p["caption"].replace("\n", " ⏎ ")[:200])
        return 0

    token = lies_token()
    if not token:
        log("FEHLER: IG_TOKEN fehlt.")
        if geaendert:
            speichere_state(state)
        return 1
    ig = Instagram(token)
    ig_id = ig.konto()
    fehler = False
    for p in faellig:
        if not poste_einen(ig, ig_id, p, state, jetzt):
            fehler = True
    return 1 if fehler else 0


def poste_einen(ig, ig_id, p, state, jetzt):
    """Einen fälligen Beitrag veröffentlichen. True = erledigt oder später erneut versuchen,
    False = Fehler bei Instagram."""
    log(f"Fällig: {p['ordner']} ({p['typ']}, {len(p['medien'])} Datei(en), Quelle {p.get('quelle')})")
    urls = [media_url(p["ordner"], m) for m in p["medien"]]
    fehlend = [u for u in urls if not url_erreichbar(u)]
    if fehlend:
        log(f"Dateien noch nicht öffentlich erreichbar (GitHub Pages baut evtl. noch): {fehlend[0]}")
        log("Nächster Lauf versucht es erneut.")
        speichere_state(state)
        return True

    # Schutz gegen Doppelposts (z. B. wenn der letzte Stand nicht gespeichert wurde).
    # Storys haben keine Caption und stehen nicht in /media – dort hilft nur der Stand.
    if p["typ"] != "story" and p["caption"].strip() in ig.letzte_captions(ig_id):
        log("Gleiche Caption ist schon online – als veröffentlicht vermerkt, nicht erneut gepostet.")
        state[p["ordner"]] = {"status": "schon_online", "notiert": jetzt.isoformat(timespec="minutes")}
        speichere_state(state)
        return True

    if p["typ"] == "story" and ig.story_schon_online(ig_id, p["zeitpunkt"]):
        log("Seit dem geplanten Zeitpunkt ist schon eine Story online – nicht erneut gepostet.")
        state[p["ordner"]] = {"status": "schon_online", "notiert": jetzt.isoformat(timespec="minutes")}
        speichere_state(state)
        return True

    try:
        media_id, link = ig.veroeffentliche(ig_id, p)
    except (ApiFehler, requests.RequestException) as e:
        log(f"FEHLER beim Veröffentlichen von {p['ordner']}: {e}")
        n = state.get("_fehlversuche", {}).get(p["ordner"], 0) + 1
        state.setdefault("_fehlversuche", {})[p["ordner"]] = n
        if n >= 3:
            state[p["ordner"]] = {"status": "fehler", "meldung": str(e)[:300],
                                  "notiert": jetzt.isoformat(timespec="minutes")}
        speichere_state(state)
        return False

    eintrag = {"status": "veroeffentlicht", "typ": p["typ"], "media_id": media_id, "link": link,
               "gepostet": datetime.now(TZ).isoformat(timespec="minutes")}
    state[p["ordner"]] = eintrag
    state.get("_fehlversuche", {}).pop(p["ordner"], None)
    speichere_state(state)  # Instagram-Stand sofort sichern
    log(f"Veröffentlicht: {p['ordner']} → {link or media_id}")
    facebook_mitposten(p, eintrag)
    speichere_state(state)
    return True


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
    # Test (21.12.2026): Darf das Konto Instagram-Musik für Reels suchen? (Audio-API, nur lesen)
    ergebnis = {"verbunden": f"@{CONFIG['instagram_username']}"}
    try:
        mus = ig.get("ig_audio", audio_type="music", user_id=ig_id, search_query="piano").get("data", [])
        ergebnis["reel_musik"] = "verfuegbar"
        ergebnis["reel_musik_treffer"] = len(mus)
        for name, extra in (("trend", {}), ("suche_love", {"search_query": "love"})):
            try:
                d = ig.get("ig_audio", audio_type="music", user_id=ig_id, **extra).get("data", [])
                ergebnis[f"reel_musik_{name}"] = [m.get("title") for m in d[:5]] or "leer"
            except (ApiFehler, requests.RequestException) as e:
                ergebnis[f"reel_musik_{name}"] = f"fehler: {str(e)[:200]}"
        if not mus:  # ohne Treffer auch eigene Originaltöne testen
            try:
                d = ig.get("ig_audio", audio_type="original_sound", user_id=ig_id).get("data", [])
                ergebnis["reel_originalton"] = len(d)
            except (ApiFehler, requests.RequestException) as e:
                ergebnis["reel_originalton"] = f"fehler: {str(e)[:200]}"
        ergebnis["reel_musik_beispiele"] = [
            {k: m.get(k) for k in ("title", "display_artist", "duration_in_ms", "is_ads_eligible")} for m in mus[:3]]
        log(f"Musik für Reels (Audio-API): verfügbar, {len(mus)} Treffer für „piano“.")
    except (ApiFehler, requests.RequestException) as e:
        ergebnis["reel_musik"] = "nicht_verfuegbar"
        ergebnis["reel_musik_fehler"] = str(e)[:300]
        log(f"Musik für Reels (Audio-API): nicht verfügbar – {e}")
    # Ergebnis ohne Zeitstempel speichern (öffentlich lesbar, keine Schlüssel) – nur geändert wird committet
    ziel = ROOT / "state" / "check.json"
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(json.dumps(ergebnis, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    fb_token = lies_fb_token()
    if not fb_token:
        log("Facebook: kein Schlüssel (Secret FB_TOKEN fehlt) – es wird nur auf Instagram gepostet.")
        return 0
    try:
        fb = Facebook(fb_token)
        an = "aktiv" if CONFIG.get("facebook_mitposten") else "AUS (config.json facebook_mitposten)"
        log(f"Facebook: verbunden mit Seite „{fb.seite_name}“ (ID {fb.seite_id}) – Mitposten {an}.")
    except (ApiFehler, requests.RequestException) as e:
        log(f"Facebook: FEHLER – {e}")
        return 1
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


def cmd_stand_mischen(args):
    """Für den Workflow-Schritt „Stand speichern“: gesicherten eigenen Stand (args.datei) in den
    gerade geholten GitHub-Stand einmischen, statt bei einem Konflikt abzubrechen."""
    eigen = json.loads(Path(args.datei).read_text(encoding="utf-8"))
    speichere_state(mische_state(lade_state(), eigen))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--now", help="Zeit simulieren, z. B. 2026-12-08T12:10")
    sub.add_parser("check")
    sub.add_parser("refresh-token")
    m = sub.add_parser("stand-mischen")
    m.add_argument("datei")
    args = ap.parse_args()
    try:
        return {"run": cmd_run, "check": cmd_check, "refresh-token": cmd_refresh,
                "stand-mischen": cmd_stand_mischen}[args.cmd](args)
    except ApiFehler as e:
        log(f"FEHLER: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
