import json
from datetime import datetime
from pathlib import Path

from livre.alertes import ecrire_alerte


def lire_lignes(dossier: Path) -> list[dict]:
    fichiers = list((dossier / "journal").glob("*.jsonl"))
    assert len(fichiers) == 1
    return [json.loads(ligne) for ligne in fichiers[0].read_text(encoding="utf-8").splitlines()]


def test_ligne_conforme(tmp_path: Path) -> None:
    assert ecrire_alerte(tmp_path, "message", "Livre : test", "veille") is True
    ligne = lire_lignes(tmp_path)[0]
    assert set(ligne) == {"v", "ts", "agent", "session", "projet", "type", "resume", "detail"}
    assert ligne["v"] == 1
    assert ligne["agent"] == "livre"
    assert ligne["session"] is None
    assert ligne["projet"] == "veille"
    assert ligne["type"] == "message"
    assert ligne["resume"] == "Livre : test"
    assert ligne["detail"] is None
    assert "+" in ligne["ts"]
    assert datetime.fromisoformat(ligne["ts"]).microsecond == 0


def test_journal_inaccessible(tmp_path: Path) -> None:
    (tmp_path / "journal").write_text("ceci n'est pas un dossier", encoding="utf-8")
    assert ecrire_alerte(tmp_path, "erreur", "Livre : test", None) is False


def test_ajout_sans_ecraser(tmp_path: Path) -> None:
    assert ecrire_alerte(tmp_path, "message", "première", "veille")
    assert ecrire_alerte(tmp_path, "erreur", "seconde", "veille")
    assert [ligne["resume"] for ligne in lire_lignes(tmp_path)] == ["première", "seconde"]
