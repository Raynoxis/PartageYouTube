"""Rejoue la regle du portail sur toutes les plaques deja lues par Frigate.

  python3 rejouer_tolerance.py /chemin/vers/frigate.db "AA-123-AA,BB-456-BB"

Meme regle que l'automatisation : la lecture est ramenee a la premiere plaque
au format AA123AA qu'elle contient (un F ou un caractere parasite autour ne
compte pas), puis elle doit etre exacte, ou toleree a une erreur pres
(lettre en trop, en moins ou fausse) pour une lecture d'au moins 6
caracteres, W et V comptant pour un seul caractere, de meme que Q, O, D
et 0 ; si deux plaques de la liste conviennent, rien ne s'ouvre.
Affiche les lectures tolerees, a verifier une par une sur leur photo
(http://IP_DU_SERVEUR:5000/api/events/<id>/snapshot.jpg), puis les
lectures refusees qui restent proches d'une plaque de la liste.
"""
import json
import re
import sqlite3
import sys

CANON = str.maketrans({"Q": "O", "D": "O", "0": "O", "W": "V"})


PLAQUE_FR = re.compile("[A-Z]{2}[0-9]{3}[A-Z]{2}")


def norm(p):
    return re.sub("[^A-Z0-9]", "", (p or "").upper())


def cle(p):
    """Comme l'automatisation : la premiere plaque AA123AA trouvee dans la lecture, sinon la lecture entiere."""
    p = norm(p)
    trouve = PLAQUE_FR.search(p)
    return trouve.group(0) if trouve else p


def distance(a, b):
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[-1]


def autorisee(lue, liste):
    if lue in liste:
        return lue
    if len(lue) < 6:
        return ""
    ok = {p for p in liste if distance(lue.translate(CANON), p.translate(CANON)) <= 1}
    return ok.pop() if len(ok) == 1 else ""


def main(db, liste_brute):
    liste = [cle(p) for p in liste_brute.split(",") if cle(p)]
    base = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    lectures = []
    for eid, sub, data in base.execute(
            "select id, sub_label, data from event where camera = 'cameraOuest'"
            " and label = 'license_plate' order by start_time"):
        lue = cle(json.loads(data or "{}").get("recognized_license_plate") or sub)
        if lue:
            lectures.append((eid, lue))
    exactes = [l for l in lectures if l[1] in liste]
    tolerees = [(e, l, autorisee(l, liste)) for e, l in lectures if l not in liste and autorisee(l, liste)]
    refusees = [(e, l) for e, l in lectures if not autorisee(l, liste)]
    print("%d lectures : %d exactes, %d tolerees, %d refusees"
          % (len(lectures), len(exactes), len(tolerees), len(refusees)))
    print("\nTolerees, a verifier sur la photo :")
    for e, l, p in tolerees:
        print("  %-10s -> %-8s %s" % (l, p, e))
    print("\nRefusees mais proches d'une plaque de la liste (2 erreurs ou moins) :")
    for e, l in refusees:
        d = min(distance(l, p) for p in liste)
        if d <= 2:
            print("  %-10s a %d de la liste  %s" % (l, d, e))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
