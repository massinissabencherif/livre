"""Écriture best-effort des alertes dans le journal du labo."""

from __future__ import annotations

import fcntl
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def ecrire_alerte(dossier: Path, type: str, resume: str, projet: str | None) -> bool:
    if type not in {"message", "erreur"}:
        raise ValueError("Type d'alerte invalide")
    maintenant = datetime.now(ZoneInfo("Europe/Paris"))
    ligne = {
        "v": 1,
        "ts": maintenant.isoformat(timespec="seconds"),
        "agent": "livre",
        "session": None,
        "projet": projet,
        "type": type,
        "resume": resume,
        "detail": None,
    }
    journal = Path(dossier) / "journal"
    chemin = journal / f"{maintenant:%Y-%m-%d}.jsonl"
    try:
        journal.mkdir(parents=True, exist_ok=True)
        with chemin.open("a", encoding="utf-8") as fichier:
            fcntl.flock(fichier.fileno(), fcntl.LOCK_EX)
            fichier.write(json.dumps(ligne, ensure_ascii=False, separators=(",", ":")) + "\n")
            fichier.flush()
            fcntl.flock(fichier.fileno(), fcntl.LOCK_UN)
    except OSError:
        return False
    return True
