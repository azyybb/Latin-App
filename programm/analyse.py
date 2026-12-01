"""
analyse.py  -  Lernfortschritt und Defizite
===========================================
Alles, was der Reiter "Fehler -> Auswertung" zeigt:

  * Kennzahlen      Antworten, Fehlerquote, gelernte und sichere Vokabeln,
                    Textabdeckung (wie viel eines echten lateinischen Textes
                    aus Woertern besteht, die man sicher kann)
  * Verlauf         Antworten je Tag (ab Version 1.8 mitgeschrieben) und
                    Fehlerliste je Woche (neu dazu / geschafft)
  * Baustellen      wichtige Woerter, die man oft falsch hat
  * Wortart/Lektion Fehlerquote, Fehlerpunkte, Fehlervokabeln, Wichtigkeit
                    und Textverlust (= Fehler gewichtet mit Wichtigkeit)
  * Wort            alles zu einer Vokabel
  * Wichtig         die haeufigsten Woerter einer Lektionsauswahl

Wichtigkeit: wie oft das Lemma in klassischen Texten vorkommt
(daten/haeufigkeit.json, erzeugt von haeufigkeit_bauen.py).
"""

import json
from datetime import date, datetime, timedelta

import fehler_datenbank as FD
import pfade
import vokabel_search as quiz
from bettervokable_search import WORTART_ORDER


def haeufigkeit_laden():
    try:
        with open(pfade.HAEUFIGKEIT, encoding="utf-8") as fh:
            daten = json.load(fh)
        if isinstance(daten.get("vokabeln"), dict) and daten.get("woerter_gesamt"):
            return daten
    except (OSError, ValueError):
        pass
    return {"woerter_gesamt": 0, "vokabeln": {}}


def index_bauen(db, haeufigkeit):
    """Schluessel -> alles Feste zu einer Vokabel (fuer alle Nutzer gleich)."""
    index = {}
    for g in db.groups:
        for e in g["entries"]:
            k = FD.schluessel(g, e)
            info = index.get(k)
            if info is None:
                h = haeufigkeit["vokabeln"].get(k) or {}
                info = index[k] = {
                    "wortart": g["wortart"], "lektionen": set(), "eigen": False,
                    "latein": quiz.grundform(g, e) or e["latein"], "roh": e["latein"],
                    "deutsch": e["deutsch"], "anzahl": h.get("anzahl"), "rang": h.get("rang"),
                    "lemma": h.get("lemma") or k}
            info["lektionen"].add(e["lektion"])
            info["eigen"] = info["eigen"] or FD.ist_eigenname(g, e)
    return index


def _prozent(teil, ganz, stellen=0):
    if not ganz:
        return 0
    wert = 100 * teil / ganz
    return round(wert, stellen) if stellen else round(wert)


class Analyse:
    def __init__(self, trainer, d):
        t = self.t = trainer
        self.index = t.index
        self.W = t.haeufigkeit["woerter_gesamt"] or 1
        eigen = d.get("eigennamen")
        self.eigen = eigen if isinstance(eigen, bool) else t.einstellungen.werte["eigennamen_zaehlen"]
        self.stat = t.statistik.vokabeln
        self.aktiv = dict(t.fehler.aktive())

    # -------------------------------------------------- Bausteine
    def zaehlt(self, k):
        info = self.index.get(k)
        return bool(info) and (self.eigen or not info["eigen"])

    def sicher(self, k):
        z = self.stat.get(k)
        return bool(z) and z["richtig"] + z["perfekt"] > z["falsch"] and k not in self.aktiv

    def status(self, k):
        if k in self.aktiv:
            return "fehler"
        if self.sicher(k):
            return "sicher"
        return "unsicher" if k in self.stat else "neu"

    def quote_wort(self, k):
        z = self.stat.get(k)
        return z["falsch"] / z["abfragen"] if z and z["abfragen"] else None

    def zeile_wort(self, k, **mehr):
        info = self.index[k]
        z = self.stat.get(k) or {}
        return dict({"k": k, "latein": info["latein"], "deutsch": info["deutsch"],
                     "wortart": info["wortart"], "anzahl": info["anzahl"], "rang": info["rang"],
                     "anteil": _prozent(info["anzahl"] or 0, self.W, 2),
                     "abfragen": z.get("abfragen", 0), "falsch": z.get("falsch", 0),
                     "richtig": z.get("richtig", 0) + z.get("perfekt", 0),
                     "status": self.status(k)}, **mehr)

    # -------------------------------------------------- Gesamtbild
    def auswertung(self):
        t = self.t

        def leer():
            return {"abfragen": 0, "falsch": 0, "offen": 0, "vokabeln": 0, "abgefragt": 0,
                    "sicher": 0, "_gewicht": {}, "_verlust": {}}
        wortarten, lektionen, gesamt = {}, {}, leer()

        def gewicht(ziel, info, p):
            """Wichtigkeit und Textverlust - jedes Lemma nur einmal je Gruppe
            (ego/me/mihi sind ein Lemma)."""
            if not info["anzahl"]:
                return
            ziel["_gewicht"][info["lemma"]] = info["anzahl"]
            if p is not None:
                alt = ziel["_verlust"].get(info["lemma"], 0)
                ziel["_verlust"][info["lemma"]] = max(alt, info["anzahl"] * p)

        for k, info in self.index.items():
            if not self.zaehlt(k):
                continue
            z = self.stat.get(k)
            p = self.quote_wort(k)
            sicher = self.sicher(k)
            for ziel in (wortarten.setdefault(info["wortart"], leer()), gesamt):
                ziel["vokabeln"] += 1
                if z:
                    ziel["abfragen"] += z["abfragen"]
                    ziel["falsch"] += z["falsch"]
                    ziel["abgefragt"] += 1 if z["abfragen"] else 0
                ziel["sicher"] += 1 if sicher else 0
                gewicht(ziel, info, p)
            # Lektionen: Antworten dort, wo gefragt wurde (aeltere: erste Lektion)
            teile = t.statistik.anteile(k, min(info["lektionen"])) if z else {}
            for n in info["lektionen"]:
                ziel = lektionen.setdefault(n, leer())
                ziel["vokabeln"] += 1
                teil = teile.get(n)
                if teil:
                    ziel["abfragen"] += teil["abfragen"]
                    ziel["falsch"] += teil["falsch"]
                    ziel["abgefragt"] += 1 if teil["abfragen"] else 0
                ziel["sicher"] += 1 if sicher else 0
                gewicht(ziel, info, teil["falsch"] / teil["abfragen"] if teil and teil["abfragen"] else None)
        for k, v in self.aktiv.items():
            if not self.zaehlt(k):
                continue
            info = self.index[k]
            wortarten[info["wortart"]]["offen"] += 1
            gesamt["offen"] += 1
            n = t._fehler_lektion(k, v, min(info["lektionen"]))
            if n in lektionen:
                lektionen[n]["offen"] += 1

        def fertig(z, name):
            gew, verl = z.pop("_gewicht"), z.pop("_verlust")
            return dict(z, name=name, quote=_prozent(z["falsch"], z["abfragen"]),
                        gewicht=_prozent(sum(gew.values()), self.W, 1),
                        verlust=_prozent(sum(verl.values()), self.W, 2))

        reihen_w = [fertig(z, w) for w, z in wortarten.items()]
        reihen_l = [fertig(z, f"Lektion {n}") for n, z in sorted(lektionen.items())]
        abdeckung = {}
        for k, info in self.index.items():
            if self.zaehlt(k) and info["anzahl"] and self.sicher(k):
                abdeckung[info["lemma"]] = info["anzahl"]
        g = fertig(gesamt, "gesamt")
        g["abdeckung"] = _prozent(sum(abdeckung.values()), self.W, 1)
        return {
            "eigennamen": self.eigen,
            "haeufigkeit": bool(t.haeufigkeit["woerter_gesamt"]),
            "gesamt": g,
            "wortart": sorted(reihen_w, key=lambda z: WORTART_ORDER.index(z["name"])
                              if z["name"] in WORTART_ORDER else 99),
            "lektion": reihen_l,
            "verlauf": self.verlauf(),
            "wochen": self.wochen(),
            "baustellen": self.baustellen(),
        }

    def verlauf(self, tage=28):
        heute = date.today()
        liste = []
        for i in range(tage - 1, -1, -1):
            tag = (heute - timedelta(days=i)).isoformat()
            z = self.t.statistik.tage.get(tag, {})
            liste.append({"tag": tag, **{f: z.get(f, 0) for f in FD.Statistik.TAG_FELDER}})
        return {"tage": liste, "seit": min(self.t.statistik.tage) if self.t.statistik.tage else None}

    def wochen(self, anzahl=12):
        """Fehlerliste je Woche: neu hineingekommen / geschafft - aus den
        Zeitstempeln der Fehlerliste, also auch rueckwirkend."""
        heute = date.today()
        montag = heute - timedelta(days=heute.weekday())
        starts = [montag - timedelta(weeks=i) for i in range(anzahl - 1, -1, -1)]
        zeilen = [{"woche": s.isoformat(), "neu": 0, "geschafft": 0} for s in starts]

        def eintragen(stempel, feld):
            try:
                tag = datetime.fromisoformat(stempel).date()
            except (TypeError, ValueError):
                return
            for i in range(len(starts) - 1, -1, -1):
                if tag >= starts[i]:
                    zeilen[i][feld] += 1
                    return
        for k, v in self.t.fehler.vokabeln.items():
            if not self.zaehlt(k):
                continue
            eintragen(v.get("seit"), "neu")
            if v.get("archiviert"):
                eintragen(v.get("geschafft_am"), "geschafft")
        return zeilen

    def baustellen(self, anzahl=12):
        """Wichtige Woerter, die man oft falsch hat: Haeufigkeit x Fehlerquote."""
        kandidaten = []
        for k in set(self.stat) | set(self.aktiv):
            info = self.index.get(k)
            if not info or not self.zaehlt(k) or not info["anzahl"]:
                continue
            p = self.quote_wort(k)
            if p is None:
                p = 1.0 if k in self.aktiv else 0
            if p <= 0:
                continue
            kandidaten.append((info["anzahl"] * p, k, p))
        kandidaten.sort(reverse=True)
        return [self.zeile_wort(k, quote=round(100 * p)) for _w, k, p in kandidaten[:anzahl]]

    # -------------------------------------------------- Einzelnes Wort
    def wort(self, k):
        info = self.index.get(k)
        if not info:
            return {"fehler": "Diese Vokabel gibt es nicht."}
        z = self.stat.get(k) or {}
        teile = self.t.statistik.anteile(k, min(info["lektionen"])) if z else {}
        f = self.t.fehler.vokabeln.get(k)
        antwort = self.zeile_wort(
            k, lektionen=sorted(info["lektionen"]), roh=info["roh"], eigenname=info["eigen"],
            je_lektion=[{"lektion": n, "abfragen": x["abfragen"], "falsch": x["falsch"],
                         "richtig": x["richtig"] + x["perfekt"]} for n, x in sorted(teile.items())],
            erst=z.get("erst"), zuletzt=z.get("zuletzt"),
            jedes=round(self.W / info["anzahl"]) if info["anzahl"] else None,
            ziel=self.t.fehler.ziel)
        if f:
            antwort["fehlerliste"] = {"punkte": f["punkte"], "archiviert": f["archiviert"],
                                      "seit": f.get("seit"), "geschafft_am": f.get("geschafft_am"),
                                      "fortschritt": self.t.fehler.fortschritt(f)}
        return antwort

    # -------------------------------------------------- Wichtigste Woerter
    def wichtig(self, d):
        t = self.t
        text = str(d.get("lektionen", "alle"))
        lektionen = quiz.lektionen_parsen(text, t.lektionen)
        if not lektionen:
            return {"fehler": "Keine gültige Lektionsangabe. Beispiele: 1-15 · 3,5 · alle"}
        try:
            wie_viele = max(5, min(200, int(d.get("anzahl", 30))))
        except (TypeError, ValueError):
            wie_viele = 30
        auswahl = [k for k, info in self.index.items()
                   if info["lektionen"] & lektionen and info["anzahl"] and self.zaehlt(k)]
        auswahl.sort(key=lambda k: -self.index[k]["anzahl"])
        oben = auswahl[:wie_viele]

        def abdeckung(keys, nur_sicher=False):
            lemmata = {}
            for k in keys:
                if not nur_sicher or self.sicher(k):
                    lemmata[self.index[k]["lemma"]] = self.index[k]["anzahl"]
            return _prozent(sum(lemmata.values()), self.W, 1)
        return {"zeilen": [self.zeile_wort(k) for k in oben],
                "gesamt_woerter": len(auswahl), "abdeckung_oben": abdeckung(oben),
                "abdeckung_alle": abdeckung(auswahl), "abdeckung_sicher": abdeckung(auswahl, True),
                "sicher_oben": sum(1 for k in oben if self.sicher(k))}
