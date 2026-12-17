"""Chargement fermé par défaut de la configuration du Livre."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path

from .erreurs import ConfigInvalide


@dataclass(frozen=True)
class ConfigLivre:
    plafond_ueur: int
    seuil_alerte: Decimal
    taux_usd_eur: Decimal


def dossier_labo(dossier: Path | None = None) -> Path:
    if dossier is not None:
        return Path(dossier)
    if valeur := os.environ.get("LABO_IA_DIR"):
        return Path(valeur)
    return Path.home() / ".labo-ia"


def _decimal(valeur: object, nom: str) -> Decimal:
    if isinstance(valeur, bool):
        raise ConfigInvalide(f"Configuration invalide : {nom}")
    try:
        nombre = Decimal(str(valeur))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ConfigInvalide(f"Configuration invalide : {nom}") from exc
    if not nombre.is_finite():
        raise ConfigInvalide(f"Configuration invalide : {nom}")
    return nombre


def charger_config(dossier: Path) -> ConfigLivre:
    chemin = Path(dossier) / "config.toml"
    try:
        with chemin.open("rb") as fichier:
            donnees = tomllib.load(fichier)
        section = donnees["livre"]
        plafond = _decimal(section["plafond_mensuel_eur"], "plafond_mensuel_eur")
        seuil = _decimal(section["seuil_alerte"], "seuil_alerte")
        taux = _decimal(section["taux_usd_eur"], "taux_usd_eur")
        if plafond <= 0 or not (Decimal("0") < seuil <= Decimal("1")) or taux <= 0:
            raise ConfigInvalide("Configuration [livre] hors limites")
        plafond_ueur = int((plafond * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
    except ConfigInvalide:
        raise
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigInvalide(f"Configuration du Livre absente ou invalide : {chemin}") from exc
    return ConfigLivre(plafond_ueur, seuil, taux)
