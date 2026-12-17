import multiprocessing
from datetime import datetime, timezone
from pathlib import Path

from livre.erreurs import PlafondAtteint, RegistreIndisponible
from livre.registre import Registre


def reserver(args: tuple[str, int]) -> str:
    dossier, numero = args
    try:
        Registre(Path(dossier)).reserver(f"p{numero}", "modele", 600_000, 10_000_000)
        return "ok"
    except PlafondAtteint:
        return "plafond"
    except RegistreIndisponible:
        return "indisponible"


def test_concurrence_processus(tmp_path: Path) -> None:
    Registre(tmp_path)
    contexte = multiprocessing.get_context("spawn")
    with contexte.Pool(20) as pool:
        resultats = pool.map(reserver, [(str(tmp_path), n) for n in range(20)])
    assert resultats.count("ok") == 16
    assert resultats.count("plafond") == 4
    assert "indisponible" not in resultats
    mois = datetime.now(timezone.utc).strftime("%Y-%m")
    assert Registre(tmp_path).depense_mois(mois) == 16 * 600_000
