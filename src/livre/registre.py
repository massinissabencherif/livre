"""Registre SQLite transactionnel des appels et réservations."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterator
from zoneinfo import ZoneInfo

from .config import charger_config
from .coupe import Coupe, lire_coupe
from .erreurs import ConfigInvalide, CoupeCircuit, PlafondAtteint, RegistreIndisponible
from .tarifs import Jetons


SCHEMA = """
CREATE TABLE IF NOT EXISTS appels (
    id INTEGER PRIMARY KEY,
    cree_le TEXT NOT NULL,
    regle_le TEXT NULL,
    mois TEXT NOT NULL,
    jour_paris TEXT NOT NULL,
    projet TEXT NOT NULL,
    fournisseur TEXT NOT NULL,
    modele TEXT NOT NULL,
    statut TEXT NOT NULL,
    borne_ueur INTEGER NOT NULL,
    cout_ueur INTEGER NULL,
    jetons_entree INTEGER NULL,
    jetons_sortie INTEGER NULL,
    jetons_cache_ecriture_5m INTEGER NULL,
    jetons_cache_ecriture_1h INTEGER NULL,
    jetons_cache_lecture INTEGER NULL,
    motif TEXT NULL,
    id_requete TEXT NULL
);
CREATE TABLE IF NOT EXISTS alertes (
    mois TEXT NOT NULL,
    seuil TEXT NOT NULL,
    emise_le TEXT NOT NULL,
    PRIMARY KEY (mois, seuil)
);
"""


@dataclass(frozen=True)
class Etat:
    jour_ueur: int
    mois_ueur: int
    plafond_ueur: int | None
    reservations: int
    coupe: Coupe | None


def _utc(instant: datetime) -> datetime:
    if instant.tzinfo is None:
        return instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc)


class Registre:
    def __init__(
        self,
        dossier: Path,
        maintenant: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.dossier = Path(dossier)
        self.maintenant = maintenant
        self.chemin = self.dossier / "livre" / "registre.sqlite3"
        try:
            self.chemin.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connexion()) as connexion:
                connexion.execute("PRAGMA journal_mode=WAL")
                connexion.executescript(SCHEMA)
        except sqlite3.Error as exc:
            raise RegistreIndisponible("Registre SQLite indisponible") from exc
        except OSError as exc:
            raise RegistreIndisponible("Dossier du registre indisponible") from exc

    def _connexion(self) -> sqlite3.Connection:
        connexion = sqlite3.connect(
            self.chemin,
            isolation_level=None,
            timeout=5.0,
        )
        try:
            connexion.row_factory = sqlite3.Row
            connexion.execute("PRAGMA busy_timeout=5000")
            return connexion
        except Exception:
            connexion.close()
            raise

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connexion: sqlite3.Connection | None = None
        try:
            connexion = self._connexion()
            connexion.execute("BEGIN IMMEDIATE")
            yield connexion
            connexion.execute("COMMIT")
        except sqlite3.Error as exc:
            if connexion is not None:
                try:
                    connexion.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise RegistreIndisponible("Registre SQLite indisponible") from exc
        except Exception:
            if connexion is not None:
                try:
                    connexion.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            if connexion is not None:
                connexion.close()

    def _instant(self) -> datetime:
        return _utc(self.maintenant())

    @staticmethod
    def _depense(connexion: sqlite3.Connection, mois: str) -> int:
        ligne = connexion.execute(
            """SELECT COALESCE(SUM(
                CASE WHEN statut = 'reserve' THEN borne_ueur ELSE cout_ueur END
            ), 0) AS total
            FROM appels WHERE mois = ? AND statut IN ('reserve', 'regle', 'incertain')""",
            (mois,),
        ).fetchone()
        return int(ligne["total"])

    @staticmethod
    def _basculer_orphelines(connexion: sqlite3.Connection, instant: datetime) -> None:
        limite = (instant - timedelta(hours=1)).isoformat()
        connexion.execute(
            """UPDATE appels
               SET statut = 'incertain', cout_ueur = borne_ueur, regle_le = ?,
                   motif = 'Réservation orpheline depuis plus d’une heure'
               WHERE statut = 'reserve' AND cree_le < ?""",
            (instant.isoformat(), limite),
        )

    @staticmethod
    def _inserer(
        connexion: sqlite3.Connection,
        instant: datetime,
        projet: str,
        modele: str,
        statut: str,
        borne_ueur: int,
        cout_ueur: int | None,
        motif: str | None,
    ) -> int:
        curseur = connexion.execute(
            """INSERT INTO appels (
                cree_le, regle_le, mois, jour_paris, projet, fournisseur, modele,
                statut, borne_ueur, cout_ueur, motif
            ) VALUES (?, NULL, ?, ?, ?, 'anthropic', ?, ?, ?, ?, ?)""",
            (
                instant.isoformat(),
                instant.strftime("%Y-%m"),
                instant.astimezone(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d"),
                projet,
                modele,
                statut,
                borne_ueur,
                cout_ueur,
                motif,
            ),
        )
        return int(curseur.lastrowid)

    def reserver(self, projet: str, modele: str, borne_ueur: int, plafond_ueur: int) -> int:
        instant = self._instant()
        erreur: Exception | None = None
        identifiant = 0
        with self._transaction() as connexion:
            self._basculer_orphelines(connexion, instant)
            try:
                coupe = lire_coupe(self.dossier)
            except OSError as exc:
                raise RegistreIndisponible("Coupe-circuit illisible") from exc
            if coupe is not None:
                motif = f"Coupe-circuit actif : {coupe.raison}"
                self._inserer(connexion, instant, projet, modele, "refuse", borne_ueur, 0, motif)
                erreur = CoupeCircuit(motif)
            elif self._depense(connexion, instant.strftime("%Y-%m")) + borne_ueur > plafond_ueur:
                motif = "Plafond mensuel atteint"
                self._inserer(connexion, instant, projet, modele, "refuse", borne_ueur, 0, motif)
                erreur = PlafondAtteint(motif)
            else:
                identifiant = self._inserer(
                    connexion, instant, projet, modele, "reserve", borne_ueur, None, None
                )
        if erreur is not None:
            raise erreur
        return identifiant

    def regler(self, id: int, cout_ueur: int, jetons: Jetons, id_requete: str | None) -> None:
        with self._transaction() as connexion:
            connexion.execute(
                """UPDATE appels SET statut = 'regle', regle_le = ?, cout_ueur = ?,
                    jetons_entree = ?, jetons_sortie = ?, jetons_cache_ecriture_5m = ?,
                    jetons_cache_ecriture_1h = ?, jetons_cache_lecture = ?, id_requete = ?
                    WHERE id = ?""",
                (
                    self._instant().isoformat(), cout_ueur, jetons.entree, jetons.sortie,
                    jetons.ecriture_5m, jetons.ecriture_1h, jetons.lecture, id_requete, id,
                ),
            )

    def echouer(self, id: int, motif: str) -> None:
        self._terminer(id, "echec", motif, 0)

    def incertain(
        self,
        id: int,
        motif: str,
        cout_ueur: int,
        *,
        jetons: Jetons | None = None,
        id_requete: str | None = None,
    ) -> None:
        if jetons is None:
            self._terminer(id, "incertain", motif, cout_ueur)
            return
        with self._transaction() as connexion:
            connexion.execute(
                """UPDATE appels SET statut = 'incertain', regle_le = ?, cout_ueur = ?,
                    jetons_entree = ?, jetons_sortie = ?, jetons_cache_ecriture_5m = ?,
                    jetons_cache_ecriture_1h = ?, jetons_cache_lecture = ?, motif = ?,
                    id_requete = ? WHERE id = ?""",
                (
                    self._instant().isoformat(), cout_ueur, jetons.entree, jetons.sortie,
                    jetons.ecriture_5m, jetons.ecriture_1h, jetons.lecture, motif,
                    id_requete, id,
                ),
            )

    def _terminer(self, id: int, statut: str, motif: str, cout_ueur: int) -> None:
        with self._transaction() as connexion:
            connexion.execute(
                "UPDATE appels SET statut = ?, regle_le = ?, cout_ueur = ?, motif = ? WHERE id = ?",
                (statut, self._instant().isoformat(), cout_ueur, motif, id),
            )

    def refuser(self, projet: str, modele: str, motif: str) -> None:
        instant = self._instant()
        with self._transaction() as connexion:
            self._inserer(connexion, instant, projet, modele, "refuse", 0, 0, motif)

    def depense_mois(self, mois: str) -> int:
        try:
            with closing(self._connexion()) as connexion:
                return self._depense(connexion, mois)
        except sqlite3.Error as exc:
            raise RegistreIndisponible("Registre SQLite indisponible") from exc

    def etat(self, mois: str | None = None) -> Etat:
        instant = self._instant()
        try:
            plafond_ueur = charger_config(self.dossier).plafond_ueur
        except ConfigInvalide:
            plafond_ueur = None
        with self._transaction() as connexion:
            self._basculer_orphelines(connexion, instant)
            mois_courant = mois or instant.strftime("%Y-%m")
            jour = instant.astimezone(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d")
            mois_ueur = self._depense(connexion, mois_courant)
            ligne_jour = connexion.execute(
                """SELECT COALESCE(SUM(
                    CASE WHEN statut = 'reserve' THEN borne_ueur ELSE cout_ueur END
                ), 0) AS total FROM appels
                WHERE jour_paris = ? AND statut IN ('reserve', 'regle', 'incertain')""",
                (jour,),
            ).fetchone()
            reservations = int(connexion.execute(
                "SELECT COUNT(*) AS n FROM appels WHERE statut = 'reserve'"
            ).fetchone()["n"])
        try:
            coupe = lire_coupe(self.dossier)
        except OSError as exc:
            raise RegistreIndisponible("Coupe-circuit illisible") from exc
        return Etat(int(ligne_jour["total"]), mois_ueur, plafond_ueur, reservations, coupe)

    def alerte_a_emettre(self, mois: str, seuil: str) -> bool:
        with self._transaction() as connexion:
            curseur = connexion.execute(
                "INSERT OR IGNORE INTO alertes (mois, seuil, emise_le) VALUES (?, ?, ?)",
                (mois, seuil, self._instant().isoformat()),
            )
            return curseur.rowcount == 1
