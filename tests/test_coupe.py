from pathlib import Path

from livre.coupe import couper, lire_coupe, retablir


def test_couper_lire_retablir(tmp_path: Path) -> None:
    coupe = couper(tmp_path, "urgence budget")
    assert coupe.raison == "urgence budget"
    assert coupe.depuis
    assert lire_coupe(tmp_path) == coupe
    assert retablir(tmp_path) is True
    assert lire_coupe(tmp_path) is None
    assert retablir(tmp_path) is False
