"""Coupe-circuit sur fichier, volontairement simple et visible."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Coupe:
    depuis: str
    raison: str


def _chemin(dossier: Path) -> Path:
    return Path(dossier) / "livre" / "COUPE"


def couper(dossier: Path, raison: str) -> Coupe:
    coupe = Coupe(datetime.now(timezone.utc).isoformat(), raison)
    chemin = _chemin(dossier)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(f"{coupe.depuis}\n{coupe.raison}\n", encoding="utf-8")
    return coupe


def retablir(dossier: Path) -> bool:
    try:
        _chemin(dossier).unlink()
    except FileNotFoundError:
        return False
    return True


def lire_coupe(dossier: Path) -> Coupe | None:
    try:
        lignes = _chemin(dossier).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    depuis = lignes[0] if lignes else ""
    raison = "\n".join(lignes[1:])
    return Coupe(depuis, raison)
