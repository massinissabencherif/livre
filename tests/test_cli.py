import json
import sqlite3
from pathlib import Path

import pytest

from livre import etat as lire_etat
from livre.__main__ import main
from livre.registre import Registre
from livre.tarifs import Jetons


def configurer(dossier: Path) -> None:
    (dossier / "config.toml").write_text(
        "[livre]\nplafond_mensuel_eur = 10\nseuil_alerte = 0.8\ntaux_usd_eur = 1.0\n",
        encoding="utf-8",
    )


def test_etat_sans_registre(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    configurer(tmp_path)
    assert main(["etat", "--dossier", str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert "0,00 €" in sortie
    assert "10,00 €" in sortie
    assert "(0,00 %)" in sortie
    assert not (tmp_path / "livre" / "registre.sqlite3").exists()


def test_api_etat_sans_registre_ne_cree_pas_le_fichier(tmp_path: Path) -> None:
    configurer(tmp_path)
    courant = lire_etat(tmp_path)
    assert (courant.jour_ueur, courant.mois_ueur, courant.reservations) == (0, 0, 0)
    assert not (tmp_path / "livre" / "registre.sqlite3").exists()


def test_journal_sans_registre_ne_cree_pas_le_fichier(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    configurer(tmp_path)
    assert main(["journal", "--dossier", str(tmp_path)]) == 0
    assert capsys.readouterr().out == ""
    assert not (tmp_path / "livre" / "registre.sqlite3").exists()


def test_etat_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    configurer(tmp_path)
    assert main(["--dossier", str(tmp_path), "etat", "--json"]) == 0
    donnees = json.loads(capsys.readouterr().out)
    assert donnees == {
        "jour_eur": "0.00",
        "mois_eur": "0.00",
        "plafond_eur": "10.00",
        "pourcentage": "0.00",
        "reservations": 0,
        "coupe": None,
    }


def test_couper_retablir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["couper", "--raison", "maintenance", "--dossier", str(tmp_path)]) == 0
    assert "maintenance" in capsys.readouterr().out
    configurer(tmp_path)
    assert main(["etat", "--dossier", str(tmp_path)]) == 0
    assert "maintenance" in capsys.readouterr().out
    assert main(["retablir", "--dossier", str(tmp_path)]) == 0
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main(["couper", "--dossier", str(tmp_path)])


def test_journal_du_jour(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    configurer(tmp_path)
    registre = Registre(tmp_path)
    identifiant = registre.reserver("veille", "claude-haiku-5-5", 10, 100)
    registre.regler(identifiant, 5, Jetons(1, 1, 0, 0, 0), "req")
    jour = registre.etat()
    assert jour.jour_ueur == 5
    with sqlite3.connect(tmp_path / "livre" / "registre.sqlite3") as connexion:
        jour_ligne = connexion.execute(
            "SELECT jour_paris FROM appels WHERE id = ?", (identifiant,)
        ).fetchone()[0]
    assert main(["journal", "--jour", jour_ligne, "--dossier", str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert '"statut": "regle"' in sortie
    assert "content" not in sortie
    assert "messages" not in sortie


def test_config_invalide_code_retour(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["etat", "--dossier", str(tmp_path)]) != 0
    assert "configuration" in capsys.readouterr().err.lower()
