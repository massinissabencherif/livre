"""Interface en ligne de commande du Livre."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from .client import etat as lire_etat
from .config import charger_config, dossier_labo
from .coupe import couper, retablir
from .erreurs import ErreurLivre, RegistreIndisponible


def _decimal(ueur: int | None) -> str | None:
    if ueur is None:
        return None
    return f"{Decimal(ueur) / Decimal(1_000_000):.2f}"


def _francais(ueur: int | None) -> str:
    valeur = _decimal(ueur)
    return "—" if valeur is None else valeur.replace(".", ",") + " €"


def _extraire_dossier(argv: list[str]) -> tuple[list[str], Path | None]:
    resultat: list[str] = []
    dossier: Path | None = None
    index = 0
    while index < len(argv):
        argument = argv[index]
        if argument == "--dossier":
            if index + 1 >= len(argv):
                raise ValueError("--dossier attend un chemin")
            dossier = Path(argv[index + 1])
            index += 2
        elif argument.startswith("--dossier="):
            dossier = Path(argument.split("=", 1)[1])
            index += 1
        else:
            resultat.append(argument)
            index += 1
    return resultat, dossier


def _parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(prog="livre")
    parseur.add_argument("--dossier", type=Path, help="dossier du labo (accepté aussi après la commande)")
    commandes = parseur.add_subparsers(dest="commande", required=True)
    etat = commandes.add_parser("etat", help="afficher l’état du budget")
    etat.add_argument("--json", action="store_true", dest="en_json")
    journal = commandes.add_parser("journal", help="afficher le registre")
    journal.add_argument("--jour", help="jour de Paris au format AAAA-MM-JJ")
    couper_cmd = commandes.add_parser("couper", help="activer le coupe-circuit")
    couper_cmd.add_argument("--raison", required=True)
    commandes.add_parser("retablir", help="désactiver le coupe-circuit")
    return parseur


def _commande_etat(dossier: Path, en_json: bool) -> int:
    courant = lire_etat(dossier)
    plafond = courant.plafond_ueur
    pourcentage = (
        Decimal(courant.mois_ueur) * 100 / Decimal(plafond)
        if plafond
        else Decimal(0)
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    coupe_json = (
        {"depuis": courant.coupe.depuis, "raison": courant.coupe.raison}
        if courant.coupe
        else None
    )
    if en_json:
        print(json.dumps({
            "jour_eur": _decimal(courant.jour_ueur),
            "mois_eur": _decimal(courant.mois_ueur),
            "plafond_eur": _decimal(plafond),
            "pourcentage": f"{pourcentage:.2f}",
            "reservations": courant.reservations,
            "coupe": coupe_json,
        }, ensure_ascii=False))
        return 0
    print(f"Jour : {_francais(courant.jour_ueur)}")
    taux = f"{pourcentage:.2f}".replace(".", ",")
    print(f"Mois : {_francais(courant.mois_ueur)} / {_francais(plafond)} ({taux} %)")
    print(f"Réservations en cours : {courant.reservations}")
    if courant.coupe:
        print(f"Coupe-circuit : actif depuis {courant.coupe.depuis} — {courant.coupe.raison}")
    else:
        print("Coupe-circuit : inactif")
    return 0


def _commande_journal(dossier: Path, jour: str | None) -> int:
    charger_config(dossier)
    chemin = dossier / "livre" / "registre.sqlite3"
    if not chemin.exists():
        return 0
    jour = jour or datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d")
    try:
        with closing(sqlite3.connect(chemin, timeout=5.0)) as connexion:
            connexion.row_factory = sqlite3.Row
            lignes = connexion.execute(
                "SELECT * FROM appels WHERE jour_paris = ? ORDER BY id", (jour,)
            ).fetchall()
    except sqlite3.Error as exc:
        raise RegistreIndisponible("Registre SQLite indisponible") from exc
    for ligne in lignes:
        print(json.dumps(dict(ligne), ensure_ascii=False, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments_bruts = list(sys.argv[1:] if argv is None else argv)
    try:
        arguments, dossier_extrait = _extraire_dossier(arguments_bruts)
    except ValueError as exc:
        print(f"livre : {exc}", file=sys.stderr)
        return 2
    parseur = _parseur()
    options = parseur.parse_args(arguments)
    racine = dossier_labo(dossier_extrait or options.dossier)
    try:
        if options.commande == "etat":
            return _commande_etat(racine, options.en_json)
        if options.commande == "journal":
            return _commande_journal(racine, options.jour)
        if options.commande == "couper":
            coupe = couper(racine, options.raison)
            print(f"Coupe-circuit activé depuis {coupe.depuis} : {coupe.raison}")
            return 0
        if options.commande == "retablir":
            supprime = retablir(racine)
            print("Coupe-circuit désactivé" if supprime else "Coupe-circuit déjà inactif")
            return 0
    except (ErreurLivre, OSError) as exc:
        print(f"livre : {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
