"""
fehler_datenbank.py  -  merkt sich falsch beantwortete Vokabeln
===============================================================
Gespeichert wird in fehler_liste.json neben den Programmdateien, damit die
Liste ein Programmende ueberlebt.

Punktekonto:
    * Eine falsch beantwortete Vokabel kommt mit 0 Punkten in die Liste.
    * richtig  ->  +1 Punkt
    * falsch   ->  -1 Punkt (nie unter 0)
    * bei ZIEL_PUNKTE Punkten gilt sie als geschafft und wandert ins Archiv.

Archivierte Vokabeln bleiben mit ihrer Bilanz gespeichert.  Wer spaeter wieder
darauf hereinfaellt, bekommt sie samt Vorgeschichte zurueck in die Liste.
"""

import json
import os
from datetime import date, datetime
from pathlib import Path

import pfade
from bettervokable_search import norm

DATEI = pfade.FEHLERLISTE
STATISTIK_DATEI = pfade.STATISTIK
ZIEL_PUNKTE = 3
VERSION = 1


def jetzt():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def schreiben(pfad, daten):
    """Erst in eine Nebendatei, dann umbenennen: ein Absturz mittendrin darf
    den bereits gespeicherten Stand nicht zerstoeren."""
    pfade.lernstand_bereitstellen()
    neben = pfad.with_name(pfad.name + ".tmp")
    try:
        pfad.parent.mkdir(parents=True, exist_ok=True)   # Website: Ordner je Nutzer
        with open(neben, "w", encoding="utf-8") as fh:
            json.dump(daten, fh, ensure_ascii=False, indent=1)
        os.replace(neben, pfad)
    except OSError:
        return False
    return True


def schluessel(gruppe, eintrag):
    """Stabiler Name einer Vokabel - unabhaengig von der Reihenfolge in der
    Datenbank, damit gespeicherte Eintraege spaeter wiedergefunden werden.
    Verben laufen ueber den Infinitiv, sonst ueber das Lemma."""
    if gruppe["wortart"] == "Verb" and gruppe.get("inf"):
        kern = norm(gruppe["inf"])
    else:
        kern = norm(eintrag["latein"])
    return f"{gruppe['wortart']}|{kern}"


def ist_eigenname(gruppe, eintrag):
    """Eigennamen (Iuppiter, Ianiculum, Caesar, Roma, Romam ...) sind in der
    Vokabeldatei grossgeschrieben.  Wendungen ("Salve!") und Adjektive
    ("Romanus" = römisch) zaehlen als normale Vokabeln."""
    return (eintrag["latein"].strip()[:1].isupper()
            and gruppe["wortart"] not in ("Wendung", "Adjektiv"))


class FehlerListe:
    """Laedt, pflegt und speichert die Fehlervokabeln."""

    def __init__(self, pfad=DATEI, ziel=ZIEL_PUNKTE):
        self.pfad = Path(pfad)
        self.ziel = ziel             # so oft richtig, dann ist sie raus (Einstellungen)
        self.vokabeln = {}
        self.warnung = None
        self.laden()

    # ------------------------------------------------------------ Datei
    def laden(self):
        try:
            with open(self.pfad, encoding="utf-8") as fh:
                daten = json.load(fh)
        except FileNotFoundError:
            return
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as ex:
            # Eine kaputte Datei wird beiseitegelegt statt ueberschrieben -
            # vielleicht laesst sich daraus noch etwas retten.
            self.warnung = f"Die Fehlerliste war beschädigt ({ex}).  Sie liegt jetzt neben dem Programm als fehler_liste.defekt.json."
            try:
                self.pfad.replace(self.pfad.with_name("fehler_liste.defekt.json"))
            except OSError:
                pass
            return
        if not isinstance(daten, dict):
            return
        roh = daten.get("vokabeln")
        if not isinstance(roh, dict):
            return
        for k, v in roh.items():
            if isinstance(v, dict) and v.get("latein"):
                v.setdefault("punkte", 0)
                v.setdefault("falsch", 1)
                v.setdefault("richtig", 0)
                v.setdefault("archiviert", False)
                self.vokabeln[k] = v

    def speichern(self):
        daten = {"version": VERSION, "geaendert": jetzt(), "vokabeln": self.vokabeln}
        if not schreiben(self.pfad, daten):
            self.warnung = "Die Fehlerliste konnte nicht gespeichert werden."
            return False
        return True

    # ------------------------------------------------------------ Pflege
    def _neu(self, gruppe, eintrag):
        return {
            "latein": eintrag["latein"],
            "deutsch": eintrag["deutsch"],
            "lektion": eintrag["lektion"],
            "wortart": gruppe["wortart"],
            "punkte": 0,
            "falsch": 0,
            "richtig": 0,
            "seit": jetzt(),
            "zuletzt": jetzt(),
            "archiviert": False,
            "geschafft_am": None,
        }

    def falsch(self, gruppe, eintrag):
        """Vokabel eintragen bzw. einen Punkt abziehen.  Gibt den Eintrag zurück."""
        k = schluessel(gruppe, eintrag)
        v = self.vokabeln.get(k)
        if v is None:
            v = self.vokabeln[k] = self._neu(gruppe, eintrag)
        elif v["archiviert"]:
            # Rueckfall: zurueck in die Übung, die Bilanz bleibt erhalten.
            v["archiviert"] = False
            v["geschafft_am"] = None
            v["punkte"] = 0
        else:
            v["punkte"] = max(0, v["punkte"] - 1)
        v["falsch"] += 1
        v["zuletzt"] = jetzt()
        # Bedeutung und Lektion mitziehen, falls die Vokabeldatei sich ändert
        v["latein"], v["deutsch"] = eintrag["latein"], eintrag["deutsch"]
        v["lektion"], v["wortart"] = eintrag["lektion"], gruppe["wortart"]
        self.speichern()
        return v

    def richtig(self, gruppe, eintrag):
        """Punkt gutschreiben, falls die Vokabel in der Übung ist.
        Gibt (Eintrag, geschafft) zurück; (None, False) wenn sie nicht drin ist."""
        k = schluessel(gruppe, eintrag)
        v = self.vokabeln.get(k)
        if v is None or v["archiviert"]:
            return None, False
        v["punkte"] += 1
        v["richtig"] += 1
        v["zuletzt"] = jetzt()
        geschafft = v["punkte"] >= self.ziel
        if geschafft:
            v["archiviert"] = True
            v["geschafft_am"] = jetzt()
        self.speichern()
        return v, geschafft

    def zuruecksetzen(self, k):
        v = self.vokabeln.get(k)
        if not v:
            return
        v["punkte"] = 0
        v["archiviert"] = False
        v["geschafft_am"] = None
        v["zuletzt"] = jetzt()
        self.speichern()

    def entfernen(self, k):
        if self.vokabeln.pop(k, None) is not None:
            self.speichern()

    def alles_loeschen(self):
        self.vokabeln.clear()
        self.speichern()

    def viele_entfernen(self, schluessel):
        """Mehrere Eintraege auf einmal (Lektionen zuruecksetzen). Gibt die Anzahl zurueck."""
        weg = [k for k in schluessel if k in self.vokabeln]
        for k in weg:
            del self.vokabeln[k]
        if weg:
            self.speichern()
        return len(weg)

    # ------------------------------------------------------------ Abfragen
    def aktive(self):
        """Zu übende Vokabeln, die schwächsten zuerst."""
        offen = [(k, v) for k, v in self.vokabeln.items() if not v["archiviert"]]
        return sorted(offen, key=lambda kv: (kv[1]["punkte"], -kv[1]["falsch"],
                                             kv[1]["lektion"], kv[1]["latein"]))

    def archiv(self):
        fertig = [(k, v) for k, v in self.vokabeln.items() if v["archiviert"]]
        return sorted(fertig, key=lambda kv: kv[1].get("geschafft_am") or "", reverse=True)

    def zahlen(self):
        aktiv = self.aktive()
        return {"offen": len(aktiv), "geschafft": len(self.archiv()),
                "falsch_gesamt": sum(v["falsch"] for v in self.vokabeln.values())}

    def paare(self, db, archiv=False):
        """Die offenen (oder mit archiv=True die geschafften) Vokabeln als
        (gruppe, eintrag) - Paare für das Quiz.
        Einträge, die es in der Vokabeldatei nicht mehr gibt, fallen weg."""
        index = {}
        for g in db.groups:
            for e in g["entries"]:
                index.setdefault(schluessel(g, e), (g, e))
        ergebnis = []
        for k, _v in (self.archiv() if archiv else self.aktive()):
            if k in index:
                ergebnis.append(index[k])
        return ergebnis

    def fortschritt(self, v):
        """●●○ als kleine Fortschrittsanzeige."""
        voll = max(0, min(self.ziel, v["punkte"]))
        return "●" * voll + "○" * (self.ziel - voll)


class Statistik:
    """Zaehlt dauerhaft mit, wie viel geuebt wurde.

    Gespeichert wird in statistik.json:
      * abfragen  - wie viele Fragen insgesamt beantwortet wurden
      * perfekt / richtig / falsch - wie sie ausgegangen sind
      * vokabeln  - je Vokabel dieselben Zaehler; die Anzahl der Eintraege ist
                    die Zahl der EINZELNEN Vokabeln, die schon drankamen
    """

    FELDER = ("abfragen", "perfekt", "richtig", "falsch")

    def __init__(self, pfad=STATISTIK_DATEI):
        self.pfad = Path(pfad)
        self.gesamt = {f: 0 for f in self.FELDER}
        self.vokabeln = {}
        self.tage = {}               # "2026-12-02" -> Zaehler: Lernverlauf ab jetzt
        self.seit = None
        self.warnung = None
        self.laden()

    TAG_FELDER = ("abfragen", "richtig", "falsch", "neu")

    # ------------------------------------------------------------ Datei
    def laden(self):
        try:
            with open(self.pfad, encoding="utf-8") as fh:
                daten = json.load(fh)
        except FileNotFoundError:
            self.seit = jetzt()
            return
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as ex:
            self.warnung = f"Die Statistik war beschädigt ({ex}) und beginnt von vorn."
            self.seit = jetzt()
            return
        if not isinstance(daten, dict):
            self.seit = jetzt()
            return
        for f in self.FELDER:
            wert = daten.get("gesamt", {}).get(f, 0)
            self.gesamt[f] = wert if isinstance(wert, int) and wert >= 0 else 0
        roh = daten.get("vokabeln")
        if isinstance(roh, dict):
            for k, v in roh.items():
                if isinstance(v, dict):
                    eintrag = {f: int(v.get(f, 0) or 0) for f in self.FELDER}
                    je = v.get("je_lektion")
                    if isinstance(je, dict):
                        eintrag["je_lektion"] = {
                            str(l): {f: int(z.get(f, 0) or 0) for f in self.FELDER}
                            for l, z in je.items() if isinstance(z, dict)}
                    for feld in ("erst", "zuletzt"):           # Daten, ab jetzt mitgeschrieben
                        if isinstance(v.get(feld), str):
                            eintrag[feld] = v[feld]
                    self.vokabeln[k] = eintrag
        tage = daten.get("tage")
        if isinstance(tage, dict):
            self.tage = {t: {f: int(z.get(f, 0) or 0) for f in self.TAG_FELDER}
                         for t, z in tage.items() if isinstance(z, dict)}
        self.seit = daten.get("seit") or jetzt()

    def speichern(self):
        # Verlauf: das letzte gute Jahr reicht
        for alt in sorted(self.tage)[:-400]:
            del self.tage[alt]
        daten = {"version": VERSION, "seit": self.seit, "geaendert": jetzt(),
                 "gesamt": self.gesamt, "vokabeln": self.vokabeln, "tage": self.tage}
        if not schreiben(self.pfad, daten):
            self.warnung = "Die Statistik konnte nicht gespeichert werden."
            return False
        return True

    # ------------------------------------------------------------ Zaehlen
    def buchen(self, gruppe, eintrag, bewertung, speichern=True):
        """bewertung: "perfekt", "richtig" oder "falsch"."""
        if bewertung not in ("perfekt", "richtig", "falsch"):
            return
        k = schluessel(gruppe, eintrag)
        heute = date.today().isoformat()
        neu = k not in self.vokabeln
        eigen = self.vokabeln.setdefault(k, {f: 0 for f in self.FELDER})
        eigen.setdefault("erst", heute)
        eigen["zuletzt"] = heute
        tag = self.tage.setdefault(heute, {f: 0 for f in self.TAG_FELDER})
        tag["abfragen"] += 1
        tag["falsch" if bewertung == "falsch" else "richtig"] += 1
        tag["neu"] += 1 if neu else 0
        # Zusaetzlich je Lektion: dieselbe Vokabel kann in mehreren stehen (esse: 1 und 8)
        lektion = eigen.setdefault("je_lektion", {}).setdefault(
            str(eintrag.get("lektion", 0)), {f: 0 for f in self.FELDER})
        for ziel in (self.gesamt, eigen, lektion):
            ziel["abfragen"] += 1
            ziel[bewertung] += 1
        if speichern:
            self.speichern()

    def anteile(self, k, erste_lektion):
        """Lektion -> Zaehler fuer eine Vokabel.  Antworten von frueher, als die
        Lektion noch nicht mitgespeichert wurde, zaehlen fuer die Lektion, in
        der das Wort zuerst vorkommt."""
        v = self.vokabeln.get(k)
        if not v:
            return {}
        teile = {int(l): dict(z) for l, z in (v.get("je_lektion") or {}).items()
                 if str(l).lstrip("-").isdigit()}
        rest = {f: v[f] - sum(z[f] for z in teile.values()) for f in self.FELDER}
        if rest["abfragen"] > 0:
            ziel = teile.setdefault(erste_lektion, {f: 0 for f in self.FELDER})
            for f in self.FELDER:
                ziel[f] += max(0, rest[f])
        return teile

    def lektionen_entfernen(self, erste, lektionen, nur_zaehlen=False):
        """Alle Antworten aus den gegebenen Lektionen loeschen.
        erste: Schluessel -> erste Lektion der Vokabel.
        Gibt (betroffene Vokabeln, geloeschte Antworten) zurueck."""
        vokabeln = antworten = 0
        for k in list(self.vokabeln):
            teile = self.anteile(k, erste.get(k, 0))
            weg = {l: z for l, z in teile.items() if l in lektionen}
            if not weg:
                continue
            vokabeln += 1
            antworten += sum(z["abfragen"] for z in weg.values())
            if nur_zaehlen:
                continue
            for z in weg.values():
                for f in self.FELDER:
                    self.gesamt[f] = max(0, self.gesamt[f] - z[f])
            bleibt = {l: z for l, z in teile.items() if l not in lektionen}
            if not bleibt or not sum(z["abfragen"] for z in bleibt.values()):
                del self.vokabeln[k]
                continue
            v = {f: sum(z[f] for z in bleibt.values()) for f in self.FELDER}
            v["je_lektion"] = {str(l): z for l, z in bleibt.items()}
            for feld in ("erst", "zuletzt"):
                if feld in self.vokabeln[k]:
                    v[feld] = self.vokabeln[k][feld]
            self.vokabeln[k] = v
        if vokabeln and not nur_zaehlen:
            self.speichern()
        return vokabeln, antworten

    def viele_entfernen(self, schluessel):
        """Einzelne Vokabeln aus der Statistik nehmen und ihre Zaehler auch von der
        Gesamtsumme abziehen. Gibt die Anzahl zurueck."""
        weg = [k for k in schluessel if k in self.vokabeln]
        for k in weg:
            for f in self.FELDER:
                self.gesamt[f] = max(0, self.gesamt[f] - self.vokabeln[k][f])
            del self.vokabeln[k]
        if weg:
            self.speichern()
        return len(weg)

    def zuruecksetzen(self):
        self.gesamt = {f: 0 for f in self.FELDER}
        self.vokabeln.clear()
        self.tage.clear()
        self.seit = jetzt()
        self.speichern()

    # ------------------------------------------------------------ Abfragen
    def zahlen(self):
        z = dict(self.gesamt)
        z["einzelne"] = len(self.vokabeln)
        z["gekonnt"] = sum(1 for v in self.vokabeln.values()
                           if v["perfekt"] + v["richtig"] > 0)
        return z

    def kurzfassung(self):
        z = self.zahlen()
        return (f"gelernt: {z['einzelne']} einzelne Vokabeln  ·  "
                f"{z['abfragen']} Abfragen")


def _json_laden(pfad):
    """Datei lesen; fehlt sie oder ist sie kaputt, gibt es ein leeres dict."""
    try:
        with open(pfad, encoding="utf-8") as fh:
            daten = json.load(fh)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return daten if isinstance(daten, dict) else {}


class Einstellungen:
    """Was man unter "Einstellungen" waehlt - gespeichert in einstellungen.json
    beim Lernstand (nicht im Browser: die Handy-App bekommt bei jedem Start eine
    neue Adresse und damit einen leeren Browserspeicher)."""

    DESIGNS = ("auto", "hell", "dunkel")
    FARBEN = ("blau", "gruen", "lila", "orange", "pink", "tuerkis")
    STANDARD = {"sounds": True, "erfolg": True, "design": "auto", "farbe": "blau",
                "ziel": ZIEL_PUNKTE, "eigennamen_zaehlen": False}

    def __init__(self, pfad=pfade.EINSTELLUNGEN):
        self.pfad = Path(pfad)
        self.werte = dict(self.STANDARD)
        self.warnung = None
        self._uebernehmen(_json_laden(self.pfad))

    def _uebernehmen(self, d):
        if isinstance(d.get("sounds"), bool):
            self.werte["sounds"] = d["sounds"]
        if isinstance(d.get("erfolg"), bool):
            self.werte["erfolg"] = d["erfolg"]
        if isinstance(d.get("eigennamen_zaehlen"), bool):
            self.werte["eigennamen_zaehlen"] = d["eigennamen_zaehlen"]
        if d.get("design") in self.DESIGNS:
            self.werte["design"] = d["design"]
        if d.get("farbe") in self.FARBEN:
            self.werte["farbe"] = d["farbe"]
        try:
            ziel = int(d.get("ziel", self.werte["ziel"]))
        except (TypeError, ValueError):
            ziel = self.werte["ziel"]
        self.werte["ziel"] = max(1, min(10, ziel))

    def setzen(self, d):
        self._uebernehmen(d)
        if not schreiben(self.pfad, dict(self.werte, geaendert=jetzt())):
            self.warnung = "Die Einstellungen konnten nicht gespeichert werden."
        return dict(self.werte)


class Rekorde:
    """Highscores der Minispiele - je Spiel und Auswahl (Lektionen, Zeit) der
    beste Wert.  Gespeichert in minispiele.json beim Lernstand."""

    def __init__(self, pfad=pfade.MINISPIELE):
        self.pfad = Path(pfad)
        roh = _json_laden(self.pfad).get("rekorde")
        self.rekorde = {k: v for k, v in (roh or {}).items()
                        if isinstance(v, dict) and isinstance(v.get("punkte"), int)}

    def bester(self, schluessel):
        return self.rekorde.get(schluessel)

    def eintragen(self, schluessel, punkte, spiel, beschreibung):
        """Gibt (neuer_rekord, alter_rekord_oder_None) zurueck."""
        alt = self.rekorde.get(schluessel)
        if punkte <= 0 or (alt and punkte <= alt["punkte"]):
            return False, alt
        self.rekorde[schluessel] = {"punkte": punkte, "spiel": spiel,
                                    "beschreibung": beschreibung, "am": jetzt()}
        schreiben(self.pfad, {"version": VERSION, "geaendert": jetzt(), "rekorde": self.rekorde})
        return True, alt

    def alle(self):
        return sorted(({"k": k, **v} for k, v in self.rekorde.items()),
                      key=lambda r: (r["spiel"], -r["punkte"]))
