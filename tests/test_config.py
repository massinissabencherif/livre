from decimal import Decimal
from pathlib import Path

import pytest

from livre.config import ConfigLivre, charger_config, dossier_labo
from livre.erreurs import ConfigInvalide


def ecrire_config(dossier: Path, contenu: str) -> None:
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "config.toml").write_text(contenu, encoding="utf-8")


def test_config_valide(tmp_path: Path) -> None:
    ecrire_config(
        tmp_path,
        "[livre]\nplafond_mensuel_eur = 10\nseuil_alerte = 0.8\ntaux_usd_eur = 1.0\n",
    )
    assert charger_config(tmp_path) == ConfigLivre(
        10_000_000, Decimal("0.8"), Decimal("1.0")
    )


def test_plafond_arrondi_vers_le_bas(tmp_path: Path) -> None:
    ecrire_config(
        tmp_path,
        "[livre]\nplafond_mensuel_eur = 0.0000019\nseuil_alerte = 0.8\ntaux_usd_eur = 1.0\n",
    )
    assert charger_config(tmp_path).plafond_ueur == 1


@pytest.mark.parametrize(
    "contenu",
    [
        None,
        "[autre]\nplafond_mensuel_eur = 10\n",
        "[livre]\nplafond_mensuel_eur = 0\nseuil_alerte = 0.8\ntaux_usd_eur = 1\n",
        "[livre]\nplafond_mensuel_eur = 'x'\nseuil_alerte = 0.8\ntaux_usd_eur = 1\n",
        "[livre]\nplafond_mensuel_eur = 10\nseuil_alerte = 0\ntaux_usd_eur = 1\n",
        "[livre]\nplafond_mensuel_eur = 10\nseuil_alerte = 1.1\ntaux_usd_eur = 1\n",
        "[livre]\nplafond_mensuel_eur = 10\nseuil_alerte = 0.8\ntaux_usd_eur = 0\n",
    ],
)
def test_config_absente_ou_invalide(tmp_path: Path, contenu: str | None) -> None:
    if contenu is not None:
        ecrire_config(tmp_path, contenu)
    with pytest.raises(ConfigInvalide):
        charger_config(tmp_path)


def test_dossier_labo_priorite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / "env"
    explicite = tmp_path / "explicite"
    monkeypatch.setenv("LABO_IA_DIR", str(env))
    assert dossier_labo(explicite) == explicite
    assert dossier_labo() == env
    monkeypatch.delenv("LABO_IA_DIR")
    assert dossier_labo() == Path.home() / ".labo-ia"
