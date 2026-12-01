"""
haeufigkeit_bauen.py  -  wie wichtig ist jede Vokabel?
======================================================
Erzeugt daten/haeufigkeit.json: fuer jede Vokabel (Schluessel wie in der
Statistik), wie oft ihr Lemma in klassischen lateinischen Texten vorkommt.

Quelle: die Lemmaliste von Collatinus (Yves Ouvrard, GPL) - die Zahlen dort
stammen aus dem LASLA-Korpus (Caesar, Cicero, Vergil, Livius, ...).

    pip download --no-deps pycollatinus   (tar.gz entpacken)
    py -3 programm/haeufigkeit_bauen.py  <pfad>/pycollatinus/data/lemmes.la

Nur noetig, wenn sich die Vokabeldatei aendert.
"""

import json
import re
import sys
import unicodedata
from collections import defaultdict

import fehler_datenbank as FD
import pfade
from bettervokable_search import VokabelBase

# Unsere Vokabel -> Lemma in der Liste (wo die Zitierform abweicht)
ALIAS = {
    "esse": "sum", "adesse": "adsum", "tibi": "tu", "te": "tu", "me": "ego", "mihi": "ego",
    "nobis": "nos", "nobiscum": "nos", "secum": "se", "sui": "suus", "-que": "que",
    "-ne": "ne", "quid": "quis", "optimus": "bonus", "pessimus": "malus",
    "plurimus": "multus", "superior": "superus", "ceteri": "ceterus", "copiae": "copia",
    "auxilia": "auxilium", "vires": "uis", "opes": "ops", "litterae": "littera",
    "constat": "consto", "afferre": "adfero", "attingere": "attingo",
    "novisse / nosse": "nosco", "romam": "roma",
}


def n(text):
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return text.lower().replace("j", "i").replace("v", "u").strip(" ?!.")


def lemmaliste(pfad):
    """Lemma -> [(Anzahl, Wortart-Angabe), ...] - gleich geschriebene Woerter
    (cum Praeposition / cum Subjunktion) bleiben getrennt."""
    zahlen = defaultdict(list)
    for zeile in open(pfad, encoding="utf-8"):
        if zeile.startswith("!") or "|" not in zeile:
            continue
        felder = zeile.rstrip("\n").split("|")
        try:
            zahl = int(felder[-1])
        except ValueError:
            continue
        angabe = felder[4] if len(felder) > 5 else ""
        zahlen[n(re.sub(r"\d+$", "", felder[0].split("=")[0]))].append((zahl, angabe))
    return zahlen


def passt(wortart, angabe, modell):
    """Passt die Angabe der Liste zu unserer Wortart?"""
    a = angabe.lower()
    if wortart == "Präposition":
        return "prép" in a
    if wortart in ("Konjunktion", "Subjunktion"):
        return "conj" in a
    if wortart == "Adverb":
        return a.startswith("adv") or " adv" in a
    if wortart == "Pronomen":
        return "pron" in a or "adj. et pron" in a
    if wortart == "Verb":
        return bool(re.search(r"\b(are|ere|ire|esse|ari|eri|iri|ferre|velle|ire)\b", a)) or modell in ("amo", "moneo", "lego", "capio", "audio", "sum", "imitor", "uereor", "sequor", "patior", "potior")
    if wortart == "Substantiv":
        return bool(re.search(r"\b[mfn]\.", a)) and "adj" not in a
    if wortart == "Adjektiv":
        return "a, um" in a or "adj" in a or modell in ("doctus", "miser", "fortis", "acer", "prudens", "felix", "uetus", "pulcher")
    return True


def anzahl(zahlen, schluessel, wortart):
    eintraege = zahlen.get(schluessel)
    if not eintraege:
        return 0
    passende = [z for z, a in eintraege if passt(wortart, a, "")]
    return sum(passende) if passende else sum(z for z, _a in eintraege)


def kandidaten(eintrag):
    formen = eintrag.get("formen") or {}
    latein = re.sub(r"\(.*?\)", "", eintrag["latein"]).strip()     # "in (Abl.)" -> "in"
    namen = [ALIAS.get(latein.lower().strip(" ?!"), "")]
    namen += [formen.get(k, "") for k in ("praesens", "praesens_1sg", "nominativ", "m")]
    namen.append(latein)
    namen += latein.split("/")                                     # "e / ex"
    namen.append(latein.split(",")[0])                             # "is, ea, id" -> "is"
    return [n(x) for x in namen if x and n(x)]


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    zahlen = lemmaliste(sys.argv[1])
    gesamt = sum(z for liste in zahlen.values() for z, _a in liste)
    rangliste = sorted((z for liste in zahlen.values() for z, _a in liste), reverse=True)
    db = VokabelBase()
    ergebnis, unbekannt = {}, []
    for g in db.groups:
        for e in g["entries"]:
            k = FD.schluessel(g, e)
            if k in ergebnis:
                continue
            # die beste Fundstelle unter allen Schreibweisen (cuncti/cunctus ...)
            treffer = max((anzahl(zahlen, x, g["wortart"]) for x in kandidaten(e)), default=0)
            kern = re.sub(r"\(.*?\)", "", e["latein"]).split(",")[0].strip().replace(" / ", "/")
            if " " in kern:
                treffer = 0                                        # Mehrwortausdruck
            # 1 ist in der Liste ein Platzhalter (etiam, tam, cogito ...) - ausser bei Namen
            if g["wortart"] == "Wendung" or not treffer or (treffer <= 1 and not FD.ist_eigenname(g, e)):
                unbekannt.append(e["latein"])
                continue
            rang = 1 + sum(1 for z in rangliste if z > treffer)
            lemma = next((x for x in kandidaten(e) if anzahl(zahlen, x, g["wortart"]) == treffer), "")
            ergebnis[k] = {"anzahl": treffer, "rang": rang, "lemma": lemma}
    ziel = pfade.DATEN / "haeufigkeit.json"
    with open(ziel, "w", encoding="utf-8") as fh:
        json.dump({"quelle": "LASLA-Korpus über Collatinus (Y. Ouvrard, GPL)",
                   "woerter_gesamt": gesamt, "lemmata": len(zahlen), "vokabeln": ergebnis},
                  fh, ensure_ascii=False, indent=0, sort_keys=True)
    print(f"{len(ergebnis)} Vokabeln mit Häufigkeit, {len(unbekannt)} ohne:")
    print(", ".join(unbekannt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
