"""Tarifs versionnés et calculs prudents en micro-euros."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from importlib.resources import as_file, files
from pathlib import Path

import yaml

from .config import ConfigLivre
from .erreurs import NonTarifable


@dataclass(frozen=True)
class Palier:
    entree: Decimal
    sortie: Decimal
    ecriture_5m: Decimal
    ecriture_1h: Decimal
    lecture: Decimal


@dataclass(frozen=True)
class Tarif:
    modele: str
    bas: Palier
    haut: Palier | None
    seuil: int | None


@dataclass(frozen=True)
class Jetons:
    entree: int
    sortie: int
    ecriture_5m: int
    ecriture_1h: int
    lecture: int


def _prix(valeur: object) -> Decimal:
    try:
        resultat = Decimal(str(valeur))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise NonTarifable("Table de tarifs invalide") from exc
    if not resultat.is_finite() or resultat < 0:
        raise NonTarifable("Table de tarifs invalide")
    return resultat


def _palier(donnees: object) -> Palier:
    if not isinstance(donnees, dict):
        raise NonTarifable("Palier tarifaire absent")
    try:
        return Palier(*(_prix(donnees[nom]) for nom in (
            "entree", "sortie", "ecriture_5m", "ecriture_1h", "lecture"
        )))
    except KeyError as exc:
        raise NonTarifable("Prix manquant dans la table de tarifs") from exc


def charger_tarifs(chemin: Path | None = None) -> dict[str, Tarif]:
    try:
        if chemin is None:
            ressource = files("livre").joinpath("tarifs.yaml")
            with as_file(ressource) as chemin_ressource:
                donnees = yaml.safe_load(chemin_ressource.read_text(encoding="utf-8"))
        else:
            donnees = yaml.safe_load(Path(chemin).read_text(encoding="utf-8"))
        modeles = donnees["modeles"]
        if not isinstance(modeles, dict) or not modeles:
            raise NonTarifable("Table de tarifs vide")
        resultat: dict[str, Tarif] = {}
        for modele, description in modeles.items():
            bas = _palier(description["bas"])
            haut = _palier(description["haut"]) if "haut" in description else None
            seuil_brut = description.get("seuil_long_contexte")
            seuil = int(seuil_brut) if seuil_brut is not None else None
            if (haut is None) != (seuil is None) or (seuil is not None and seuil <= 0):
                raise NonTarifable("Palier long contexte invalide")
            tarif = Tarif(str(modele), bas, haut, seuil)
            identifiants = [str(modele), *(description.get("alias") or [])]
            for identifiant in identifiants:
                if identifiant in resultat:
                    raise NonTarifable("Alias tarifaire dupliqué")
                resultat[str(identifiant)] = tarif
        return resultat
    except NonTarifable:
        raise
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        raise NonTarifable("Table de tarifs absente ou invalide") from exc


def _arrondir_ueur(valeur: Decimal) -> int:
    return int(valeur.to_integral_value(rounding=ROUND_CEILING))


def _choisir_palier(tarif: Tarif, longueur: int) -> Palier:
    if tarif.haut is not None and tarif.seuil is not None and longueur > tarif.seuil:
        return tarif.haut
    return tarif.bas


def borne_ueur(
    octets: int,
    marge: int,
    max_tokens: int,
    tarif: Tarif,
    cfg: ConfigLivre,
) -> int:
    longueur = octets + marge
    palier = _choisir_palier(tarif, longueur)
    prix_entree = max(
        palier.entree,
        palier.ecriture_5m,
        palier.ecriture_1h,
        palier.lecture,
    )
    cout = (
        Decimal(longueur) * prix_entree
        + Decimal(max_tokens) * palier.sortie
    )
    return _arrondir_ueur(cout * Decimal("1.1") * cfg.taux_usd_eur)


def cout_ueur(
    jetons: Jetons,
    tarif: Tarif,
    cfg: ConfigLivre,
    geo_us: bool,
) -> int:
    valeurs = (
        jetons.entree,
        jetons.sortie,
        jetons.ecriture_5m,
        jetons.ecriture_1h,
        jetons.lecture,
    )
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in valeurs):
        raise NonTarifable("Compteurs de jetons invalides")
    longueur = jetons.entree + jetons.ecriture_5m + jetons.ecriture_1h + jetons.lecture
    palier = _choisir_palier(tarif, longueur)
    cout = sum(
        (Decimal(valeur) * prix for valeur, prix in zip(
            valeurs,
            (palier.entree, palier.sortie, palier.ecriture_5m, palier.ecriture_1h, palier.lecture),
            strict=True,
        )),
        Decimal(0),
    )
    multiplicateur_geo = Decimal("1.1") if geo_us else Decimal(1)
    return _arrondir_ueur(cout * multiplicateur_geo * cfg.taux_usd_eur)
