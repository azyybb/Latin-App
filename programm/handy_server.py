"""
handy_server.py  -  Oberflaeche fuer das Handy
==============================================
Ein kleiner Webserver um dieselbe Logik wie im PC-Fenster.  Die Handy-App
zeigt ihn in einem eingebauten Browserfenster.  Am PC laesst er sich zum
Ausprobieren direkt starten:

    py -3 handy_server.py          ->  http://127.0.0.1:8765

Der Quizablauf entspricht QuizReiter in vokabel_gui.py - wer dort die
Bewertung aendert, muss es hier auch tun.
"""

import json
import random
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import fehler_datenbank as FD
import grammatik as GR
import pfade
import vokabel_search as quiz
from bettervokable_search import CONJ_NAMES, FORMEN_LABEL, WORTART_ORDER, VokabelBase, norm

OBERFLAECHE = Path(__file__).with_name("handy_oberflaeche.html")
SPALTEN_NAMEN = {"lektion": "Lektion", "latein": "Vokabel", "wortart": "Wortart",
                 "deutsch": "Bedeutung", "formen": "Formen", "falsch": "Fehlern",
                 "richtig": "Richtigen"}


# Grammatik im Formen-Quiz: standardmaessig angehakt.  Partizipien,
# Konjunktiv usw. sind oft noch zu schwer - die lassen sich per Haken
# dazunehmen.
GRAMMATIK_STANDARD = ("Präsens", "Imperfekt", "Perfekt", "Plusquamperfekt", "Futur",
                      "Passiv", "Imperativ und Infinitiv",
                      "Deklination (Substantive, Adjektive)")
GRAMMATIK_WAHL = [n for n, anfaenge in quiz.FORM_BEREICHE if anfaenge]


def bereich_lesen(d):
    """Angehakte Grammatik -> Tupel von Formanfaengen (None = alles).
    Das alte Einzelfeld "bereich" geht weiterhin."""
    namen = d.get("bereiche")
    if isinstance(namen, list):
        tabelle = dict(quiz.FORM_BEREICHE)
        anfaenge = []
        for n in namen:
            for a in tabelle.get(n) or ():
                if a not in anfaenge:
                    anfaenge.append(a)
        return tuple(anfaenge)
    return dict(quiz.FORM_BEREICHE).get(d.get("bereich"))


def anzahl_lesen(wunsch, vorhanden):
    wunsch = str(wunsch).strip().lower()
    if wunsch in ("alle", "all", "*", ""):
        return vorhanden
    try:
        return max(1, min(2000, int(wunsch)))
    except ValueError:
        return min(10, vorhanden)


def auswahl_lesen(t, d):
    """Quiz-Einstellungen -> {"paare", "modus", "formen", "anzahl"}
    oder {"fehler": ...}.  Benutzt vom Quiz und von der Arena."""
    lektionen = quiz.lektionen_parsen(str(d.get("lektionen", "alle")), t.lektionen)
    if not lektionen:
        return {"fehler": f"Keine gültige Lektionsangabe. Es gibt die Lektionen "
                          f"{t.lektionen[0]}–{t.lektionen[-1]}. "
                          f"Beispiele: 1-8 · 3,5 · alle"}
    wortart = d.get("wortart", "alle")
    wortarten = None if wortart == "alle" else {wortart}
    modus = d.get("modus", "ld")
    if modus not in ("ld", "dl", "mix", "formen"):
        modus = "ld"

    bis = str(d.get("bis", "passend"))
    if bis == "alle":
        bis_lektion = None
    elif bis.isdigit():
        bis_lektion = int(bis)
    else:
        bis_lektion = max(lektionen)
    bereich = bereich_lesen(d)
    art = d.get("art", "gemischt")

    paare = quiz.gruppen_waehlen(t.db, lektionen, wortarten)
    if d.get("eigennamen", True) is False:
        paare = [(g, e) for g, e in paare if not FD.ist_eigenname(g, e)]
    if modus == "formen":
        if bereich == ():
            return {"fehler": "Bitte mindestens eine Grammatik ankreuzen."}
        paare = [(g, e) for g, e in paare if quiz.formen_zeilen(g, bis_lektion, bereich)]
    if not paare:
        return {"fehler": "Zu dieser Auswahl gibt es keine Vokabeln. Bitte anders wählen."}
    nur_neue = bool(d.get("nur_neue"))
    if nur_neue:
        # Nur was laut Statistik noch nie drankam - so wird nichts doppelt gelernt
        schon = t.statistik.vokabeln
        paare = [(g, e) for g, e in paare if FD.schluessel(g, e) not in schon]
        if not paare:
            return {"fehler": "Alle Vokabeln dieser Auswahl wurden schon mindestens "
                              "einmal abgefragt. Bitte andere Lektionen wählen oder "
                              "den Haken „nur noch nie abgefragte“ entfernen."}
    anzahl = anzahl_lesen(d.get("anzahl", "10"), len(paare))
    if nur_neue:
        anzahl = min(anzahl, len(paare))     # keine Wiederholungen
    return {"paare": paare, "modus": modus, "formen": (bis_lektion, bereich, art),
            "anzahl": anzahl}


def aufgaben_ziehen(paare, anzahl):
    return (random.sample(paare, anzahl) if anzahl <= len(paare)
            else random.choices(paare, k=anzahl))


def aufgabe_bauen(db, gruppe, eintrag, modus, formen):
    """Eine Frage samt Pruefer - None, wenn die Vokabel keine passende Form hat."""
    if modus == "formen":
        bis_lektion, bereich, art = formen
        zeilen = quiz.formen_zeilen(gruppe, bis_lektion, bereich)
        if not zeilen:
            return None
        label, person, alts = random.choice(zeilen)
        bestimmung = label + (", " + person if person else "")
        bilden = art == "bilden" or (art == "gemischt" and random.random() < 0.5)
        if bilden:
            erlaubt = {norm(a) for a in alts if norm(a)}

            def pruefe_form(antwort, erlaubt=erlaubt):
                ok, _t, exakt = quiz._passt(norm(antwort), erlaubt)
                return (quiz.PERFEKT if exakt else
                        quiz.RICHTIG if ok else quiz.FALSCH), None

            return {"frage": gruppe["lemma"],
                    "untertitel": f"Bilde die Form:  {bestimmung}",
                    "zusatz": eintrag["deutsch"],
                    "loesung": " / ".join(alts),
                    "pruefer": pruefe_form}
        return {"frage": alts[0],
                "untertitel": "Von welcher Vokabel stammt diese Form?",
                "zusatz": "",
                "loesung": f"{gruppe['lemma']}   ({bestimmung})   –   {eintrag['deutsch']}",
                "pruefer": lambda a: (quiz.pruefe_latein(a, gruppe, db)[0], None)}

    richtung = 1 if modus == "ld" else 2 if modus == "dl" else random.choice((1, 2))
    kopf = f"Lektion {eintrag['lektion']}  ·  {gruppe['wortart']}"
    if richtung == 1:
        return {"frage": eintrag["latein"],
                "untertitel": f"{kopf}  ·  ins Deutsche",
                "zusatz": "",
                "loesung": eintrag["deutsch"],
                "pruefer": lambda a: (quiz.pruefe_deutsch(a, eintrag, db, gruppe)[0], None)}

    def pruefe(antwort):
        bewertung, _treffer, form = quiz.pruefe_latein(antwort, gruppe, db)
        hinweis = (f"Das ist {form} – die Grundform heißt {eintrag['latein']}."
                   if form else None)
        return bewertung, hinweis

    return {"frage": eintrag["deutsch"],
            "untertitel": f"{kopf}  ·  ins Lateinische",
            "zusatz": "",
            "loesung": eintrag["latein"],
            "pruefer": pruefe}


def antwort_bewerten(t, gruppe, eintrag, frage, antwort):
    """Prueft, bucht Statistik und Fehlerliste und liefert die Rueckmeldung."""
    bewertung, hinweis = frage["pruefer"](antwort)
    t.statistik.buchen(gruppe, eintrag, bewertung)
    merker = ""
    geschafft = False
    if bewertung == quiz.FALSCH:
        v = t.fehler.falsch(gruppe, eintrag)
        merker = (f"Kommt in die Fehlerliste: {t.fehler.fortschritt(v)}  "
                  f"({v['falsch']}× falsch)")
    else:
        v, geschafft = t.fehler.richtig(gruppe, eintrag)
        if geschafft:
            merker = "Geschafft – diese Vokabel ist jetzt aus der Fehlerliste raus."
        elif v:
            merker = (f"Fehlerliste: {t.fehler.fortschritt(v)}  "
                      f"noch {t.fehler.ziel - v['punkte']}× richtig")
    return {"bewertung": bewertung, "antwort": antwort, "loesung": frage["loesung"],
            "formen": quiz.stammformen(gruppe, eintrag), "hinweis": hinweis or "",
            "merker": merker, "nachschlagen": eintrag["latein"], "geschafft": geschafft}


class Quiz:
    """Einstellungen -> Frage -> Antwort -> ... -> Ergebnis."""

    def __init__(self, trainer):
        self.t = trainer
        self.phase = None
        self.aufgaben = []
        self.nummer = self.punkte = 0
        self.zaehler = {}
        self.fehler_eintraege = []
        self.rueckmeldung = {}

    # -------------------------------------------------- Start
    def starten(self, d):
        a = auswahl_lesen(self.t, d)
        if "fehler" in a:
            return a
        self._beginnen(a["paare"], a["modus"], a["formen"], a["anzahl"])
        return self.zustand()

    def zaehlen(self, d):
        """Wie viele Vokabeln hat die Auswahl - und wie viele kamen noch nie dran?"""
        a = auswahl_lesen(self.t, dict(d, nur_neue=False))
        if "fehler" in a:
            return {"gesamt": 0, "neu": 0}
        schon = self.t.statistik.vokabeln
        neu = sum(1 for g, e in a["paare"] if FD.schluessel(g, e) not in schon)
        return {"gesamt": len(a["paare"]), "neu": neu}

    def fehlerliste_ueben(self, d):
        archiv = str(d.get("archiv", "")) in ("1", "true", "True")
        paare = self.t.fehler.paare(self.t.db, archiv=archiv)
        if archiv:
            random.shuffle(paare)
        if not paare:
            return {"fehler": "In der Liste steht keine Vokabel, die es in der "
                              "Vokabeldatei noch gibt."}
        self._beginnen(paare, d.get("modus", "ld"), (None, None, "gemischt"), len(paare))
        return self.zustand()

    def _beginnen(self, paare, modus, formen, anzahl):
        self.aufgaben = aufgaben_ziehen(paare, anzahl)
        self.einstellung = (modus, formen)
        self.nummer, self.punkte = 0, 0
        self.zaehler = {quiz.PERFEKT: 0, quiz.RICHTIG: 0, quiz.FALSCH: 0}
        self.fehler_eintraege = []
        self.verlauf = []                  # (Eigenname?, richtig?) je Frage
        self._naechste()

    # -------------------------------------------------- Ablauf
    def _naechste(self):
        while self.nummer < len(self.aufgaben):
            gruppe, eintrag = self.aufgaben[self.nummer]
            modus, formen = self.einstellung
            self.frage = aufgabe_bauen(self.t.db, gruppe, eintrag, modus, formen)
            if self.frage is not None:
                self.rueckmeldung = {}
                self.phase = "frage"
                return
            self.aufgaben.pop(self.nummer)       # keine Formen -> ueberspringen
        self._ergebnis()

    def pruefen(self, d):
        if self.phase != "frage":
            return self.zustand()
        antwort = str(d.get("antwort", "")).strip()
        gruppe, eintrag = self.aufgaben[self.nummer]
        self.rueckmeldung = antwort_bewerten(self.t, gruppe, eintrag, self.frage, antwort)
        bewertung = self.rueckmeldung["bewertung"]
        self.zaehler[bewertung] += 1
        eigen = FD.ist_eigenname(gruppe, eintrag)
        self.verlauf.append((eigen, bewertung != quiz.FALSCH))
        if bewertung == quiz.FALSCH:
            self.fehler_eintraege.append((eintrag, eigen))
        else:
            self.punkte += 1
        self.nummer += 1
        self.phase = "antwort"
        return self.zustand()

    def weiter(self, _d=None):
        if self.phase == "antwort":
            self._naechste()
        return self.zustand()

    def beenden(self, _d=None):
        if self.phase in ("frage", "antwort") and self.nummer:
            self._ergebnis()
        else:
            self.phase = None
        return self.zustand()

    def _ergebnis(self):
        self.phase = "ende"
        gestellt = self.nummer
        ohne = [ok for eigen, ok in getattr(self, "verlauf", []) if not eigen]
        self.ergebnis = {"punkte": self.punkte, "gestellt": gestellt,
                         "prozent": round(100 * self.punkte / gestellt) if gestellt else 0,
                         # dasselbe ohne Eigennamen - der Haken im Ergebnis waehlt
                         "punkte_ohne": sum(ohne), "gestellt_ohne": len(ohne),
                         "eigennamen": gestellt - len(ohne),
                         "eigennamen_zaehlen": self.t.einstellungen.werte["eigennamen_zaehlen"],
                         "insgesamt": self.t.lernstand_text(),
                         "fehler": [{"latein": e["latein"], "deutsch": e["deutsch"], "eigenname": eigen}
                                    for e, eigen in self.fehler_eintraege]}

    def zustand(self, _d=None):
        z = self.zaehler
        daten = {"phase": self.phase, "nummer": self.nummer, "gesamt": len(self.aufgaben),
                 "perfekt": z.get(quiz.PERFEKT, 0), "richtig": z.get(quiz.RICHTIG, 0),
                 "falsch": z.get(quiz.FALSCH, 0), "lernstand": self.t.lernstand_text()}
        if self.phase in ("frage", "antwort"):
            daten.update({k: self.frage[k] for k in ("frage", "untertitel", "zusatz")})
            daten.update(self.rueckmeldung)
        elif self.phase == "ende":
            daten.update(self.ergebnis)
        return daten


SPIELE = {"zeit": "Zeitrennen", "leben": "10 Leben", "paare": "Paare finden",
          "schwer": "Schwerste zuerst"}
MIT_UHR = ("zeit", "paare")
DAUERN = (30, 60, 120)
LEBEN = 10


def lektionen_text(lektionen, alle):
    """{1,2,3,5} -> "1–3, 5";  alle Lektionen -> "alle"."""
    zahlen = sorted(lektionen)
    if zahlen == sorted(alle):
        return "alle"
    teile, i = [], 0
    while i < len(zahlen):
        j = i
        while j + 1 < len(zahlen) and zahlen[j + 1] == zahlen[j] + 1:
            j += 1
        teile.append(str(zahlen[i]) if i == j else f"{zahlen[i]}–{zahlen[j]}")
        i = j + 1
    return ", ".join(teile)


class Minispiel:
    """Zeitrennen, 10 Leben und Paare finden - mit Highscore je Auswahl.

    Zeitrennen und 10 Leben werden hier geprueft und zaehlen wie das Quiz fuer
    Statistik und Fehlerliste.  Paare finden laeuft ganz im Browser (es muss
    schnell gehen); hier gibt es dafuer nur die Paare und den Highscore."""

    def __init__(self, trainer):
        self.t = trainer
        self.laeuft = None

    # -------------------------------------------------- Auswahl
    def _auswahl(self, d):
        spiel = d.get("spiel") if d.get("spiel") in SPIELE else "zeit"
        lektionen = quiz.lektionen_parsen(str(d.get("lektionen", "alle")), self.t.lektionen)
        if not lektionen:
            return {"fehler": f"Keine gültige Lektionsangabe. Es gibt die Lektionen "
                              f"{self.t.lektionen[0]}–{self.t.lektionen[-1]}. "
                              f"Beispiele: 1-8 · 3,5 · alle"}
        modus = d.get("modus") if d.get("modus") in ("ld", "dl", "mix") else "ld"
        try:
            dauer = int(d.get("dauer", 60))
        except (TypeError, ValueError):
            dauer = 60
        dauer = dauer if dauer in DAUERN else 60
        lek = lektionen_text(lektionen, self.t.lektionen)
        teile = [SPIELE[spiel], "Lektion " + lek if lek != "alle" else "alle Lektionen"]
        if spiel != "paare":
            teile.append({"ld": "La → De", "dl": "De → La", "mix": "gemischt"}[modus])
        if spiel in MIT_UHR:
            teile.append(f"{dauer} s")
        # Richtung zaehlt fuer den Rekord mit: De → La ist schwerer
        schluessel = "|".join([spiel, lek, "" if spiel == "paare" else modus,
                               str(dauer) if spiel in MIT_UHR else ""])
        return {"spiel": spiel, "lektionen": lektionen, "modus": modus, "dauer": dauer,
                "schluessel": schluessel, "beschreibung": " · ".join(teile)}

    def rekorde_liste(self, d):
        """Alle Rekorde - und mit Auswahl-Feldern zusaetzlich der passende."""
        antwort = {"alle": self.t.rekorde.alle()}
        if d.get("spiel"):
            a = self._auswahl(d)
            if "fehler" not in a:
                antwort["bester"] = self.t.rekorde.bester(a["schluessel"])
                antwort["beschreibung"] = a["beschreibung"]
        return antwort

    # -------------------------------------------------- Ablauf
    def starten(self, d):
        a = self._auswahl(d)
        if "fehler" in a:
            return a
        paare = quiz.gruppen_waehlen(self.t.db, a["lektionen"], None)
        if not paare:
            return {"fehler": "Zu dieser Auswahl gibt es keine Vokabeln."}
        if a["spiel"] == "schwer":
            paare = self._schwerste(paare)
            if not paare:
                return {"fehler": "In dieser Auswahl hast du noch keine Vokabel falsch "
                                  "beantwortet – hier gibt es nichts Schweres."}
        else:
            random.shuffle(paare)
        a.update(paare=paare, punkte=0, falsch=0, leben=LEBEN, nummer=0, frage=None,
                 beginn=time.monotonic())
        self.laeuft = a
        antwort = {"spiel": a["spiel"], "beschreibung": a["beschreibung"], "dauer": a["dauer"],
                   "gesamt": len(paare),
                   "leben": LEBEN, "punkte": 0, "rekord": self.t.rekorde.bester(a["schluessel"])}
        if a["spiel"] == "paare":
            antwort["paare"] = self._paare(paare)
        else:
            antwort["frage"] = self._naechste()
        return antwort

    def _paare(self, paare):
        """Bis zu 400 Paare (Latein, Deutsch) ohne doppelte Texte."""
        ergebnis, gesehen = [], set()
        for g, e in paare:
            la, de = quiz.grundform(g, e), e["deutsch"]
            if not la or not de or la in gesehen or de in gesehen:
                continue
            gesehen.update((la, de))
            ergebnis.append({"la": la, "de": de})
            if len(ergebnis) >= 400:
                break
        return ergebnis

    def _schwerste(self, paare):
        """Nur, was schon mal falsch war - die haeufigsten Fehler zuerst.
        Eine Vokabel (gleicher Schluessel) kommt nur einmal dran."""
        bilanz, gesehen, liste = self.t.statistik.vokabeln, set(), []
        for g, e in paare:
            k = FD.schluessel(g, e)
            b = bilanz.get(k) or {}
            if not b.get("falsch") or k in gesehen:
                continue
            gesehen.add(k)
            liste.append((-b["falsch"], b.get("richtig", 0) + b.get("perfekt", 0), (g, e)))
        liste.sort(key=lambda x: (x[0], x[1]))
        return [p for _f, _r, p in liste]

    def _naechste(self):
        a = self.laeuft
        for _ in range(len(a["paare"]) * 2):
            if a["nummer"] >= len(a["paare"]) and a["spiel"] == "schwer":
                a["frage"] = None                            # alle durch
                return None
            if a["nummer"] >= len(a["paare"]):            # alle durch: neu mischen
                random.shuffle(a["paare"])
                a["nummer"] = 0
            gruppe, eintrag = a["paare"][a["nummer"]]
            a["nummer"] += 1
            frage = aufgabe_bauen(self.t.db, gruppe, eintrag, a["modus"], (None, None, "gemischt"))
            if frage is not None:
                a["frage"] = (gruppe, eintrag, frage)
                f = {k: frage[k] for k in ("frage", "untertitel", "zusatz")}
                f["nummer"] = a["nummer"]
                if a["spiel"] == "schwer":
                    b = self.t.statistik.vokabeln.get(FD.schluessel(gruppe, eintrag)) or {}
                    f["untertitel"] = f"{b.get('falsch', 0)}× falsch  ·  " + f["untertitel"]
                return f
        return None

    def _zeit_um(self):
        a = self.laeuft
        # 2 s Luft fuer die Uebertragung
        return a["spiel"] == "zeit" and time.monotonic() - a["beginn"] > a["dauer"] + 2

    def antworten(self, d):
        a = self.laeuft
        if not a or a["spiel"] == "paare" or not a["frage"]:
            return {"fehler": "Es läuft gerade kein Spiel."}
        if self._zeit_um():
            return {"ende": self.beenden({})}
        gruppe, eintrag, frage = a["frage"]
        r = antwort_bewerten(self.t, gruppe, eintrag, frage, str(d.get("antwort", "")).strip())
        if r["bewertung"] == quiz.FALSCH:
            a["falsch"] += 1
            a["leben"] -= 1
        else:
            a["punkte"] += 1
        antwort = {"bewertung": r["bewertung"], "loesung": r["loesung"],
                   "latein": eintrag["latein"], "deutsch": eintrag["deutsch"],
                   "geschafft": r["geschafft"], "punkte": a["punkte"], "leben": a["leben"]}
        if a["spiel"] == "leben" and a["leben"] <= 0:
            antwort["ende"] = self.beenden({})
        else:
            antwort["frage"] = self._naechste()
            if antwort["frage"] is None:
                antwort["ende"] = dict(self.beenden({}), alle_durch=True)
        return antwort

    def beenden(self, d):
        a = self.laeuft
        if not a:
            return {"fehler": "Es läuft gerade kein Spiel."}
        self.laeuft = None
        if a["spiel"] == "paare":
            # Paare finden zaehlt der Browser; mehr als 1 Paar pro 0,3 s geht nicht
            try:
                punkte = int(d.get("punkte", 0))
            except (TypeError, ValueError):
                punkte = 0
            vergangen = time.monotonic() - a["beginn"]
            a["punkte"] = max(0, min(punkte, int(vergangen / 0.3) + 1, 2000))
        neu, alt = self.t.rekorde.eintragen(a["schluessel"], a["punkte"], a["spiel"],
                                            a["beschreibung"])
        return {"punkte": a["punkte"], "falsch": a["falsch"], "neuer_rekord": neu,
                "vorher": alt["punkte"] if alt else None,
                "rekord": self.t.rekorde.bester(a["schluessel"]),
                "beschreibung": a["beschreibung"], "spiel": a["spiel"],
                "lernstand": self.t.lernstand_text()}


class Grundlage:
    """Was fuer alle gleich ist: Vokabeln und Grammatikthemen.  Das Laden
    dauert - die Website (web_server.py) teilt eine Grundlage unter allen
    Nutzern."""

    def __init__(self):
        self.db = VokabelBase()
        self.lektionen = sorted({e["lektion"] for e in self.db.entries})
        self.neu = GR.neu_je_lektion(self.db)
        self.themen = GR.themen(self.db)


class Trainer:
    """Haelt Vokabeln, Fehlerliste und Statistik - einmal fuer die ganze App.
    Mit `lernstand` (Ordner) bekommt jeder Website-Nutzer seinen eigenen."""

    def __init__(self, grundlage=None, lernstand=None):
        g = grundlage or Grundlage()
        self.db, self.lektionen, self.neu, self.themen = g.db, g.lektionen, g.neu, g.themen
        ordner = pfade.LERNSTAND if lernstand is None else Path(lernstand)
        self.einstellungen = FD.Einstellungen(ordner / pfade.EINSTELLUNGEN.name)
        self.fehler = FD.FehlerListe(ordner / pfade.FEHLERLISTE.name,
                                     ziel=self.einstellungen.werte["ziel"])
        self.statistik = FD.Statistik(ordner / pfade.STATISTIK.name)
        self.rekorde = FD.Rekorde(ordner / pfade.MINISPIELE.name)
        self.quiz = Quiz(self)
        self.spiel = Minispiel(self)
        self.aktionen = {
            "start": self.start, "suche": self.suche, "formen": self.formen,
            "quiz/start": self.quiz.starten, "quiz/zaehlen": self.quiz.zaehlen,
            "quiz/fehlerliste": self.quiz.fehlerliste_ueben,
            "quiz/pruefen": self.quiz.pruefen, "quiz/weiter": self.quiz.weiter,
            "quiz/beenden": self.quiz.beenden, "quiz/zustand": self.quiz.zustand,
            "fehler": self.fehlerliste, "fehler/zuruecksetzen": self.fehler_zuruecksetzen,
            "fehler/entfernen": self.fehler_entfernen,
            "grammatik": self.grammatik, "vokabeln": self.vokabeln,
            "einstellungen": self.einstellungen_setzen, "auswertung": self.auswertung,
            "lektionen/loeschen": self.lektionen_loeschen,
            "spiel/start": self.spiel.starten, "spiel/antwort": self.spiel.antworten,
            "spiel/ende": self.spiel.beenden, "spiel/rekorde": self.spiel.rekorde_liste,
        }

    # -------------------------------------------------- Allgemein
    def lernstand_text(self):
        s = self.statistik.zahlen()
        return (f"Bisher gelernt: {s['einzelne']} einzelne Vokabeln · {s['abfragen']} Abfragen "
                f"(★ {s['perfekt']} · ✓ {s['richtig']} · ✗ {s['falsch']})")

    def fuss(self):
        zahlen = self.fehler.zahlen()
        s = self.statistik.zahlen()
        return (f"{len(self.db.entries)} Vokabeln · {len(self.db.form_index)} erkannte Formen · "
                f"{zahlen['offen']} in Übung · gelernt: {s['einzelne']} einzelne / "
                f"{s['abfragen']} Abfragen")

    def start(self, _d):
        arten = ["alle"] + [w for w in WORTART_ORDER
                            if any(g["wortart"] == w for g in self.db.groups)]
        return {"lektionen": self.lektionen, "wortarten": arten,
                "bereiche": [n for n, _p in quiz.FORM_BEREICHE],
                "grammatik": GRAMMATIK_WAHL, "grammatik_standard": list(GRAMMATIK_STANDARD),
                "arten": [list(a) for a in quiz.ARTEN],
                "themen": [n for n, _s in self.themen],
                "ziel": self.fehler.ziel, "fuss": self.fuss(),
                "lernstand": self.lernstand_text(),
                "einstellungen": dict(self.einstellungen.werte),
                "warnungen": [w for w in (self.fehler.warnung, self.statistik.warnung) if w],
                "quiz": self.quiz.zustand()}

    # -------------------------------------------------- Suche
    def _gruppe_stuecke(self, gid, info=None, deutsch_treffer=False, einzug=""):
        g = self.db.groups[gid]
        kopf = f"{einzug}{g['lemma']}   ({g['wortart']}"
        if g["wortart"] == "Verb" and g.get("conj"):
            kopf += f", {CONJ_NAMES[g['conj']]}"
        stuecke = [{"t": kopf + ")", "k": "titel", "g": gid if g.get("par") else None}]

        def dazu(text, art):
            stuecke.append({"t": text, "k": art})

        if info:
            if info.get("enclitic"):
                dazu(f"{einzug}   Angehängtes {info['enclitic']} erkannt", "leise")
            if info["labels"]:
                sauber, notizen = [], []
                for label in info["labels"][:6]:
                    sauber.append(quiz.sauberes_label(label))
                    for notiz in re.findall(r"\[([^\]]*)\]", label):
                        if notiz not in notizen:
                            notizen.append(notiz)
                if len(info["labels"]) > 6:
                    sauber.append("…")
                dazu(f"{einzug}   " + "  /  ".join(sauber), "bestimmung")
                for notiz in notizen:
                    dazu(f"{einzug}   ({notiz})", "leise")
            elif info["lemma"]:
                dazu(f"{einzug}   Grundform", "bestimmung")
        if deutsch_treffer:
            dazu(f"{einzug}   (über die deutsche Bedeutung gefunden)", "leise")
        for e in sorted(g["entries"], key=lambda x: x["lektion"]):
            dazu(f"{einzug}   [Lektion {e['lektion']}]  {e['deutsch']}", "normal")
            teile = [f"{FORMEN_LABEL.get(k, k)}: {v}" for k, v in e.get("formen", {}).items()]
            if teile:
                dazu(f"{einzug}      " + "  |  ".join(teile), "leise")
            zusatz = [f"{b} {e[s]}" for s, b in (("genus", "Genus"), ("deklination", "Deklination"),
                                                 ("numerus", "nur"), ("kasus", "Kasus"))
                      if e.get(s)]
            if zusatz:
                dazu(f"{einzug}      " + "  |  ".join(zusatz), "leise")
        return stuecke

    def suche(self, d):
        wort = str(d.get("q", "")).strip()
        if not wort:
            return {"stuecke": []}
        res = self.db.search(wort)
        stuecke = []
        lat = res["latein"]
        if lat:
            stuecke.append({"t": "LATEINISCH", "k": "abschnitt"})
            for gid, info in sorted(lat.items(), key=lambda kv: not kv[1]["lemma"]):
                stuecke += self._gruppe_stuecke(gid, info)
        if res["deutsch"]:
            gezeigt = 0
            for gid, _typ in res["deutsch"]:
                if gid in lat:
                    continue
                if gezeigt == 0:
                    stuecke.append({"t": "DEUTSCHE BEDEUTUNG", "k": "abschnitt"})
                stuecke += self._gruppe_stuecke(gid, None, deutsch_treffer=True)
                gezeigt += 1
                if gezeigt >= 12:
                    stuecke.append({"t": "   … weitere Treffer nicht angezeigt", "k": "leise"})
                    break
        if res["woerter"]:
            stuecke.append({"t": "WORT FÜR WORT", "k": "abschnitt"})
            for tok, treffer in res["woerter"]:
                stuecke.append({"t": f"   ▸ {tok}", "k": "normal"})
                for gid, info in treffer.items():
                    stuecke += self._gruppe_stuecke(gid, info, einzug="   ")
        if res["wendungen"]:
            stuecke.append({"t": "KOMMT AUSSERDEM VOR IN", "k": "abschnitt"})
            for gid in res["wendungen"][:8]:
                g = self.db.groups[gid]
                e = g["entries"][0]
                stuecke.append({"t": f"   {g['lemma']}  –  {e['deutsch']}  [Lektion {e['lektion']}]",
                                "k": "normal"})
        if not stuecke:
            stuecke.append({"t": f"Keine Vokabel zu „{wort}“ gefunden.", "k": "titel"})
            if res["vorschlaege"]:
                stuecke.append({"t": "MEINTEST DU VIELLEICHT", "k": "abschnitt"})
                for gid, wert, text in res["vorschlaege"]:
                    stuecke.append({"t": f"   {text}    [{int(wert * 100)} %]", "k": "normal",
                                    "g": gid if self.db.groups[gid].get("par") else None})
            else:
                stuecke.append({"t": "Auch keine ähnlichen Wörter gefunden.", "k": "leise"})
        return {"stuecke": stuecke}

    def formen(self, d):
        g = self.db.groups[int(d["gid"])]
        gruppiert = {}
        for label, person, alts in g["par"].rows:
            voll = label + (", " + person if person else "")
            gruppiert.setdefault(label, []).append((voll[len(label):].strip(", "),
                                                    " / ".join(alts)))
        return {"titel": f"{g['lemma']}   ({g['wortart']})",
                "gruppen": [{"label": label, "zeilen": zeilen}
                            for label, zeilen in gruppiert.items()]}

    # -------------------------------------------------- Fehlerliste
    def fehlerliste(self, d):
        archiv = str(d.get("archiv", "")) in ("1", "true", "True")
        zahlen = self.fehler.zahlen()
        zeilen = self.fehler.archiv() if archiv else self.fehler.aktive()
        return {"archiv": archiv, "offen": zahlen["offen"], "geschafft": zahlen["geschafft"],
                "ziel": self.fehler.ziel, "fuss": self.fuss(),
                "zeilen": [{"k": k, "fortschritt": self.fehler.fortschritt(v),
                            "latein": v["latein"], "deutsch": v["deutsch"],
                            "lektion": v["lektion"], "falsch": v["falsch"],
                            "richtig": v["richtig"]} for k, v in zeilen]}

    # -------------------------------------------------- Auswertung
    def auswertung(self, d):
        """Wo hakt es?  Fehler nach Wortart und nach Lektion - als Quote
        (falsche Antworten / alle Antworten), als Fehlerpunkte (falsche
        Antworten) und als Fehlervokabeln (gerade in der Fehlerliste)."""
        eigen_zaehlen = d.get("eigennamen")
        if not isinstance(eigen_zaehlen, bool):
            eigen_zaehlen = self.einstellungen.werte["eigennamen_zaehlen"]
        # Schluessel -> [Wortart, Lektionen, Eigenname?].  Antworten zaehlen bei
        # der Lektion, in der gefragt wurde (aeltere: bei der ersten Lektion).
        index = {}
        for g in self.db.groups:
            for e in g["entries"]:
                k = FD.schluessel(g, e)
                info = index.setdefault(k, [g["wortart"], set(), False])
                info[1].add(e["lektion"])
                info[2] = info[2] or FD.ist_eigenname(g, e)

        def leer():
            return {"abfragen": 0, "falsch": 0, "offen": 0, "vokabeln": 0, "abgefragt": 0}
        wortarten, lektionen, gesamt = {}, {}, leer()

        def buchen(k, feld, wert, lektion_nr):
            """lektion_nr: eine Lektion, oder None = bei jeder Lektion des Worts."""
            info = index.get(k)
            if not info or (info[2] and not eigen_zaehlen):
                return
            ziele = [wortarten.setdefault(info[0], leer()), gesamt]
            nummern = info[1] if lektion_nr is None else [lektion_nr]
            for n in nummern:
                ziel = lektionen.setdefault(n, leer())
                ziel[feld] += wert
            for ziel in ziele:
                ziel[feld] += wert

        def nur_lektion(k, feld, wert, n):
            """Nur die Lektionszeile - fuer Teile einer Vokabel."""
            info = index.get(k)
            if not info or (info[2] and not eigen_zaehlen):
                return
            lektionen.setdefault(n, leer())[feld] += wert

        for k, info in index.items():
            for n in info[1]:
                nur_lektion(k, "vokabeln", 1, n)
            if not (info[2] and not eigen_zaehlen):
                wortarten.setdefault(info[0], leer())["vokabeln"] += 1
                gesamt["vokabeln"] += 1
        for k, z in self.statistik.vokabeln.items():
            info = index.get(k)
            if not info:
                continue
            # Wortart und Gesamt: die Summe
            if not (info[2] and not eigen_zaehlen):
                for ziel in (wortarten.setdefault(info[0], leer()), gesamt):
                    ziel["abfragen"] += z.get("abfragen", 0)
                    ziel["falsch"] += z.get("falsch", 0)
                    ziel["abgefragt"] += 1 if z.get("abfragen") else 0
            # Lektionen: dort, wo gefragt wurde
            for n, teil in self.statistik.anteile(k, min(info[1])).items():
                nur_lektion(k, "abfragen", teil["abfragen"], n)
                nur_lektion(k, "falsch", teil["falsch"], n)
                if teil["abfragen"]:
                    nur_lektion(k, "abgefragt", 1, n)
        for k, v in self.fehler.aktive():
            info = index.get(k)
            if not info:
                continue
            buchen(k, "offen", 1, self._fehler_lektion(k, v, min(info[1])))

        def zeilen(gruppen, name):
            liste = []
            for schluessel, z in gruppen.items():
                if not z["abfragen"] and not z["offen"]:
                    continue
                liste.append(dict(z, name=name(schluessel),
                                  quote=round(100 * z["falsch"] / z["abfragen"]) if z["abfragen"] else 0))
            return liste

        def wortart_name(w):
            return w

        return {"eigennamen": eigen_zaehlen,
                "gesamt": dict(gesamt, quote=round(100 * gesamt["falsch"] / gesamt["abfragen"])
                               if gesamt["abfragen"] else 0),
                "wortart": sorted(zeilen(wortarten, wortart_name),
                                  key=lambda z: WORTART_ORDER.index(z["name"])
                                  if z["name"] in WORTART_ORDER else 99),
                "lektion": sorted(zeilen(lektionen, lambda n: f"Lektion {n}"),
                                  key=lambda z: int(z["name"].split()[-1]))}

    def _fehler_lektion(self, k, v, erste):
        """In welcher Lektion eine Fehlervokabel zaehlt: wo sie zuletzt falsch war,
        sofern die Statistik dort Fehler kennt - sonst wo die meisten Fehler sind."""
        teile = {l: z for l, z in self.statistik.anteile(k, erste).items() if z["falsch"]}
        if v.get("lektion") in teile or not teile:
            return v.get("lektion") if v.get("lektion") is not None else erste
        return max(teile, key=lambda l: (teile[l]["falsch"], l))

    # -------------------------------------------------- Lektionen zuruecksetzen
    def lektionen_loeschen(self, d):
        """Statistik und Fehlerliste fuer die gewaehlten Lektionen loeschen.
        Vokabeln, die auch in einer NICHT gewaehlten Lektion stehen (esse: 1 und 8),
        bleiben unberuehrt - ihre Zahlen koennen aus der anderen Lektion stammen.
        Ohne "ja": nur zaehlen, was geloescht wuerde."""
        lektionen = quiz.lektionen_parsen(str(d.get("lektionen", "")), self.lektionen)
        if not lektionen or str(d.get("lektionen", "")).strip().lower() in ("", "alle", "all", "*"):
            return {"fehler": "Bitte Lektionen angeben, z. B. 16,18 oder 16-18."}
        erste = {}                                 # Schluessel -> erste Lektion des Worts
        for g in self.db.groups:
            for e in g["entries"]:
                k = FD.schluessel(g, e)
                erste[k] = min(erste.get(k, e["lektion"]), e["lektion"])
        # Fehlerliste: die Lektion, in der zuletzt falsch beantwortet wurde
        # ... ausser sie war auch in einer anderen Lektion schon falsch
        def anderswo_falsch(k):
            return any(z["falsch"] for l, z in self.statistik.anteile(k, erste.get(k, 0)).items()
                       if l not in lektionen)
        fehl = [k for k, v in self.fehler.vokabeln.items()
                if (v.get("lektion") if v.get("lektion") is not None else erste.get(k)) in lektionen
                and not anderswo_falsch(k)]
        ja = d.get("ja") is True
        vokabeln, antworten = self.statistik.lektionen_entfernen(erste, lektionen, nur_zaehlen=not ja)
        antwort = {"statistik": vokabeln, "antworten": antworten, "fehlerliste": len(fehl),
                   "lektionen": sorted(lektionen)}
        if ja:
            self.fehler.viele_entfernen(fehl)
            # Was bleibt und noch auf eine geloeschte Lektion zeigt, umhaengen
            umgehaengt = False
            for k, v in self.fehler.vokabeln.items():
                if v.get("lektion") in lektionen:
                    neu = self._fehler_lektion(k, v, erste.get(k, 0))
                    if neu not in lektionen:
                        v["lektion"] = neu
                        umgehaengt = True
            if umgehaengt:
                self.fehler.speichern()
            antwort["geloescht"] = True
            antwort["lernstand"] = self.lernstand_text()
        return antwort

    # -------------------------------------------------- Einstellungen
    def einstellungen_setzen(self, d):
        """Ohne Felder: nur lesen.  Mit Feldern: aendern und speichern."""
        felder = {k: d[k] for k in FD.Einstellungen.STANDARD if k in d}
        werte = self.einstellungen.setzen(felder) if felder else dict(self.einstellungen.werte)
        self.fehler.ziel = werte["ziel"]
        return {"einstellungen": werte, "warnung": self.einstellungen.warnung}

    def fehler_zuruecksetzen(self, d):
        self.fehler.zuruecksetzen(d["k"])
        return self.fehlerliste(d)

    def fehler_entfernen(self, d):
        self.fehler.entfernen(d["k"])
        return self.fehlerliste(d)

    # -------------------------------------------------- Grammatik
    def grammatik(self, d):
        i = max(0, min(len(self.themen) - 1, int(d.get("i", 0))))
        name, schluessel = self.themen[i]
        seiten = GR.buchseiten(schluessel[1]) if schluessel[0] == "lektion" else []
        ungeprueft = schluessel[0] == "lektion" and GR.ist_ungeprueft(schluessel[1])
        tafeln = []
        for tafel in GR.tafeln(self.db, schluessel, self.neu):
            zeilen = tafel.text().splitlines()
            tafeln.append({"titel": zeilen[0], "warnung": zeilen[0].startswith("⚠"),
                           "text": "\n".join(zeilen[1:])})
        if ungeprueft:
            hinweis = (f"⚠ Zu Lektion {schluessel[1]} liegt keine Grammatikseite aus dem Buch "
                       f"vor – die Themen sind nur aus den Vokabeln abgeleitet und können vom "
                       f"Lehrbuch abweichen.")
        else:
            hinweis = ("Die Tabellen werden aus den Vokabeln erzeugt – ohne Längenzeichen, "
                       "weil die Formen aus dem Wortstamm gebildet werden.")
        return {"i": i, "name": name, "hinweis": hinweis, "ungeprueft": ungeprueft,
                "tafeln": tafeln, "seiten": [f"/bild/{p.name}" for p in seiten]}

    # -------------------------------------------------- Alle Vokabeln
    def vokabeln(self, d):
        gewaehlt = str(d.get("lektion", "alle"))
        nur = int(gewaehlt) if gewaehlt.isdigit() else None
        text = str(d.get("filter", "")).strip().lower()
        sortierung = d.get("sort", "lektion")
        if sortierung not in SPALTEN_NAMEN:
            sortierung = "lektion"
        zeilen = []
        for g in self.db.groups:
            for e in g["entries"]:
                if nur is not None and e["lektion"] != nur:
                    continue
                latein = quiz.grundform(g, e)
                if text:
                    heu = f"{latein} {e['latein']} {e['deutsch']}".lower()
                    if text not in heu and norm(text) not in norm(heu):
                        continue
                bilanz = self.statistik.vokabeln.get(FD.schluessel(g, e)) or {}
                falsch = bilanz.get("falsch", 0)
                richtig = bilanz.get("richtig", 0) + bilanz.get("perfekt", 0)
                if sortierung == "falsch" and not falsch:
                    continue          # hier nur, was schon mal falsch war
                if sortierung == "richtig" and not richtig:
                    continue          # hier nur, was schon mal richtig war
                zeilen.append({"lektion": e["lektion"], "latein": latein,
                               "wortart": g["wortart"], "deutsch": e["deutsch"],
                               "formen": quiz.stammformen(g, e), "roh": e["latein"],
                               "falsch": falsch, "richtig": richtig})

        def schluessel(z):
            if sortierung == "richtig":
                return (-z["richtig"], z["falsch"], z["lektion"], norm(z["latein"]))
            if sortierung == "falsch":
                # die haeufigsten Fehler oben - darum negativ
                return (-z["falsch"], z["richtig"], z["lektion"], norm(z["latein"]))
            if sortierung == "lektion":
                return (z["lektion"], norm(z["latein"]))
            if sortierung == "latein":
                return (norm(z["latein"]), z["lektion"])
            if sortierung == "deutsch":
                return (z["deutsch"].lower(), z["lektion"])
            if sortierung == "wortart":
                ordnung = (WORTART_ORDER.index(z["wortart"])
                           if z["wortart"] in WORTART_ORDER else 99)
                return (ordnung, z["lektion"], norm(z["latein"]))
            return (z["formen"].lower(), z["lektion"])

        zeilen.sort(key=schluessel, reverse=str(d.get("ab", "")) in ("1", "true", "True"))
        return {"zeilen": zeilen, "gesamt": len(self.db.entries),
                "sortiert": SPALTEN_NAMEN[sortierung]}


# --------------------------------------------------------------------------
#  Webserver
# --------------------------------------------------------------------------

_bereit = threading.Event()
_sperre = threading.Lock()
_trainer = None
_ladefehler = None


def _laden():
    global _trainer, _ladefehler
    try:
        _trainer = Trainer()
    except Exception:
        _ladefehler = traceback.format_exc()
    _bereit.set()


class Anfrage(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self._bearbeiten()

    def do_POST(self):
        self._bearbeiten()

    def _senden(self, status, inhalt, art, zwischenspeichern=False):
        self.send_response(status)
        self.send_header("Content-Type", art)
        self.send_header("Content-Length", str(len(inhalt)))
        self.send_header("Cache-Control", "max-age=86400" if zwischenspeichern else "no-store")
        self.end_headers()
        self.wfile.write(inhalt)

    def _json(self, status, daten):
        self._senden(status, json.dumps(daten, ensure_ascii=False).encode("utf-8"),
                     "application/json; charset=utf-8")

    def _bearbeiten(self):
        url = urlparse(self.path)
        pfad = unquote(url.path)
        if pfad in ("/", "/index.html"):
            return self._senden(200, OBERFLAECHE.read_bytes(), "text/html; charset=utf-8")
        if pfad.startswith("/bild/"):
            name = pfad[len("/bild/"):]
            datei = pfade.GRAMMATIK_BILDER / name
            if Path(name).name != name or datei.suffix.lower() != ".jpg" or not datei.is_file():
                return self._senden(404, b"", "text/plain")
            return self._senden(200, datei.read_bytes(), "image/jpeg", zwischenspeichern=True)
        if not pfad.startswith("/api/"):
            return self._senden(404, b"", "text/plain")

        daten = {k: v[-1] for k, v in parse_qs(url.query).items()}
        laenge = int(self.headers.get("Content-Length") or 0)
        if laenge:
            try:
                daten.update(json.loads(self.rfile.read(laenge)))
            except ValueError:
                return self._json(400, {"absturz": "Ungültige Anfrage."})
        _bereit.wait()
        if _ladefehler:
            return self._json(500, {"absturz": "Die Vokabeln konnten nicht geladen werden.\n\n"
                                               + _ladefehler})
        aktion = _trainer.aktionen.get(pfad[len("/api/"):])
        if aktion is None:
            return self._json(404, {"absturz": f"Unbekannt: {pfad}"})
        try:
            with _sperre:
                antwort = aktion(daten)
        except Exception:
            return self._json(500, {"absturz": traceback.format_exc()})
        self._json(200, antwort)


def starten(port=0):
    """Startet Laden und Server im Hintergrund.  Gibt die Adresse zurueck."""
    threading.Thread(target=_laden, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), Anfrage)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/"


def main():
    adresse = starten(8765)
    print(f"Handy-Oberflaeche laeuft:  {adresse}   (Beenden mit Strg+C)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
