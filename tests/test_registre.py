import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from livre.erreurs import PlafondAtteint, RegistreIndisponible
from livre.registre import Registre
from livre.tarifs import Jetons


class Horloge:
    def __init__(self, instant: datetime):
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant


def lignes(dossier: Path):
    connexion = sqlite3.connect(dossier / "livre" / "registre.sqlite3")
    connexion.row_factory = sqlite3.Row
    try:
        return connexion.execute("SELECT * FROM appels ORDER BY id").fetchall()
    finally:
        connexion.close()


def test_reserver_regler(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    identifiant = registre.reserver("veille", "modele", 500, 10_000)
    jetons = Jetons(10, 20, 30, 40, 50)
    registre.regler(identifiant, 321, jetons, "req_1")
    ligne = lignes(tmp_path)[0]
    assert (ligne["statut"], ligne["cout_ueur"], ligne["id_requete"]) == ("regle", 321, "req_1")
    assert ligne["jetons_cache_ecriture_5m"] == 30
    assert registre.depense_mois(ligne["mois"]) == 321


def test_echec_libere(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    identifiant = registre.reserver("veille", "modele", 500, 500)
    registre.echouer(identifiant, "HTTP 400")
    assert registre.depense_mois(datetime.now(timezone.utc).strftime("%Y-%m")) == 0
    registre.reserver("veille", "modele", 500, 500)


def test_incertain_compte(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    identifiant = registre.reserver("veille", "modele", 500, 10_000)
    registre.incertain(identifiant, "connexion", 700)
    assert registre.depense_mois(datetime.now(timezone.utc).strftime("%Y-%m")) == 700


def test_plafond_refuse_et_journalise(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    with pytest.raises(PlafondAtteint):
        registre.reserver("veille", "modele", 501, 500)
    ligne = lignes(tmp_path)[0]
    assert ligne["statut"] == "refuse"
    assert ligne["cout_ueur"] == 0
    assert "plafond" in ligne["motif"].lower()


def test_plafond_deja_depasse(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    identifiant = registre.reserver("veille", "modele", 10, 100)
    registre.regler(identifiant, 101, Jetons(1, 1, 0, 0, 0), None)
    with pytest.raises(PlafondAtteint):
        registre.reserver("veille", "modele", 1, 100)


def test_orpheline_basculee(tmp_path: Path) -> None:
    horloge = Horloge(datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    registre = Registre(tmp_path, maintenant=horloge)
    registre.reserver("veille", "modele", 500, 10_000)
    horloge.instant += timedelta(minutes=61)
    registre.reserver("veille", "modele", 100, 10_000)
    premiere = lignes(tmp_path)[0]
    assert (premiere["statut"], premiere["cout_ueur"]) == ("incertain", 500)


def test_orpheline_basculee_par_etat(tmp_path: Path) -> None:
    horloge = Horloge(datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    registre = Registre(tmp_path, maintenant=horloge)
    registre.reserver("veille", "modele", 500, 10_000)
    horloge.instant += timedelta(minutes=61)
    courant = registre.etat()
    premiere = lignes(tmp_path)[0]
    assert (premiere["statut"], premiere["cout_ueur"]) == ("incertain", 500)
    assert courant.reservations == 0


def test_mois_utc_fige(tmp_path: Path) -> None:
    horloge = Horloge(datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
    registre = Registre(tmp_path, maintenant=horloge)
    identifiant = registre.reserver("veille", "modele", 500, 10_000)
    horloge.instant = datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
    registre.regler(identifiant, 400, Jetons(1, 1, 0, 0, 0), None)
    assert registre.depense_mois("2026-12") == 400
    assert registre.depense_mois("2027-01") == 0


def test_jour_paris(tmp_path: Path) -> None:
    instant = datetime(2026, 12, 17, 23, 30, tzinfo=timezone.utc)
    registre = Registre(tmp_path, maintenant=lambda: instant)
    registre.reserver("veille", "modele", 1, 10)
    assert lignes(tmp_path)[0]["jour_paris"] == "2026-12-18"


def test_alerte_une_fois(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    assert registre.alerte_a_emettre("2026-12", "80") is True
    assert registre.alerte_a_emettre("2026-12", "80") is False


def test_registre_corrompu(tmp_path: Path) -> None:
    dossier = tmp_path / "livre"
    dossier.mkdir()
    (dossier / "registre.sqlite3").write_text("pas sqlite", encoding="utf-8")
    with pytest.raises(RegistreIndisponible):
        Registre(tmp_path)


def test_registre_verrouille(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    connexion = sqlite3.connect(registre.chemin, isolation_level=None)
    connexion.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(RegistreIndisponible):
            registre.reserver("veille", "modele", 1, 10)
    finally:
        connexion.execute("ROLLBACK")
        connexion.close()


def test_registre_existant_reouvert(tmp_path: Path) -> None:
    registre = Registre(tmp_path)
    identifiant = registre.reserver("veille", "modele", 1, 10)
    del registre
    autre = Registre(tmp_path)
    assert autre.etat().reservations == 1
    assert lignes(tmp_path)[0]["id"] == identifiant


def test_connexions_fermees_et_wal_initialise_une_fois(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connexion_originale = sqlite3.connect
    connexions = []

    class ConnexionSuivie(sqlite3.Connection):
        fermee: bool
        initialisations_wal: int

        def execute(self, sql, parameters=()):
            if sql.strip().upper() == "PRAGMA JOURNAL_MODE=WAL":
                self.initialisations_wal += 1
            return super().execute(sql, parameters)

        def close(self) -> None:
            self.fermee = True
            super().close()

    def connecter(*args, **kwargs):
        connexion = connexion_originale(*args, factory=ConnexionSuivie, **kwargs)
        connexion.fermee = False
        connexion.initialisations_wal = 0
        connexions.append(connexion)
        return connexion

    monkeypatch.setattr("livre.registre.sqlite3.connect", connecter)
    registre = Registre(tmp_path)
    registre.depense_mois(datetime.now(timezone.utc).strftime("%Y-%m"))
    registre.etat()
    assert all(connexion.fermee for connexion in connexions)
    assert sum(connexion.initialisations_wal for connexion in connexions) == 1
