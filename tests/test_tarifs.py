import random
from decimal import Decimal
from pathlib import Path

from livre.config import ConfigLivre
from livre.tarifs import Jetons, Palier, Tarif, borne_ueur, charger_tarifs, cout_ueur


CFG = ConfigLivre(10_000_000, Decimal("0.8"), Decimal("1.0"))


def test_cout_haiku_palier_bas() -> None:
    tarif = charger_tarifs()["claude-haiku-5-5"]
    assert cout_ueur(Jetons(1000, 500, 0, 0, 0), tarif, CFG, False) == 350


def test_cout_haiku_palier_haut() -> None:
    tarif = charger_tarifs()["claude-haiku-5-5"]
    assert cout_ueur(Jetons(100_001, 10, 0, 0, 0), tarif, CFG, False) == 50_026


def test_cout_cache() -> None:
    tarif = charger_tarifs()["claude-sonnet-5-5"]
    assert cout_ueur(Jetons(0, 0, 100, 100, 100), tarif, CFG, False) == 660


def test_cout_geo_us() -> None:
    tarif = charger_tarifs()["claude-haiku-5-5"]
    assert cout_ueur(Jetons(1000, 0, 0, 0, 0), tarif, CFG, True) == 110


def test_cout_taux() -> None:
    tarif = charger_tarifs()["claude-haiku-5-5"]
    cfg = ConfigLivre(10_000_000, Decimal("0.8"), Decimal("1.10"))
    assert cout_ueur(Jetons(1000, 0, 0, 0, 0), tarif, cfg, False) == 110


def test_borne_superieure_au_cout() -> None:
    alea = random.Random(42)
    tarif = charger_tarifs()["claude-haiku-5-5"]
    for _ in range(200):
        capacite = alea.randint(2_000, 150_000)
        sortie_max = alea.randint(1, 16_000)
        parts = [alea.randint(0, capacite) for _ in range(4)]
        parts.sort()
        entree, e5, e1, lecture = (
            parts[0],
            parts[1] - parts[0],
            parts[2] - parts[1],
            parts[3] - parts[2],
        )
        jetons = Jetons(entree, alea.randint(0, sortie_max), e5, e1, lecture)
        assert cout_ueur(jetons, tarif, CFG, True) <= borne_ueur(
            capacite - 2_000, 2_000, sortie_max, tarif, CFG
        )


def test_borne_bascule_palier_haut() -> None:
    tarif = charger_tarifs()["claude-haiku-5-5"]
    assert borne_ueur(98_001, 2_000, 0, tarif, CFG) == 110_002


def test_borne_prend_le_prix_entree_maximal() -> None:
    palier = Palier(
        entree=Decimal("9"),
        sortie=Decimal("1"),
        ecriture_5m=Decimal("3"),
        ecriture_1h=Decimal("2"),
        lecture=Decimal("4"),
    )
    tarif = Tarif("modele", palier, None, None)
    assert borne_ueur(1, 0, 0, tarif, CFG) == 10


def test_alias(tmp_path: Path) -> None:
    chemin = tmp_path / "tarifs.yaml"
    chemin.write_text(
        """source: https://example.test\nverifie_le: 2026-12-17\nmodeles:\n  modele-x:\n    alias: [alias-x]\n    bas: {entree: 1, sortie: 2, ecriture_5m: 1.25, ecriture_1h: 2, lecture: 0.1}\n""",
        encoding="utf-8",
    )
    tarifs = charger_tarifs(chemin)
    assert tarifs["alias-x"] is tarifs["modele-x"]
    assert "inconnu" not in tarifs
