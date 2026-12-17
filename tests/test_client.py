import json
import sqlite3
from pathlib import Path

import anthropic
import httpx2
import pytest

from livre import Client, CoupeCircuit, NonTarifable, PlafondAtteint
from livre.coupe import couper
from livre.erreurs import ConfigInvalide, RegistreIndisponible
from livre.registre import Etat
from livre.config import charger_config
from livre.tarifs import Jetons, charger_tarifs, cout_ueur


def configurer(dossier: Path, plafond: str = "10", seuil: str = "0.8") -> None:
    (dossier / "config.toml").write_text(
        f"[livre]\nplafond_mensuel_eur = {plafond}\nseuil_alerte = {seuil}\ntaux_usd_eur = 1.0\n",
        encoding="utf-8",
    )


def reponse(usage=None, **modifications):
    corps = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": [{"type": "text", "text": "réponse"}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": usage if usage is not None else {
            "input_tokens": 1000,
            "output_tokens": 500,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
            "inference_geo": "global",
            "service_tier": "standard",
        },
    }
    corps.update(modifications)
    return corps


def faux_client(actions):
    compteur = {"requêtes": 0}

    def gestionnaire(request: httpx2.Request) -> httpx2.Response:
        compteur["requêtes"] += 1
        action = actions[min(compteur["requêtes"] - 1, len(actions) - 1)]
        if isinstance(action, Exception):
            action.request = request
            raise action
        if isinstance(action, int):
            return httpx2.Response(
                action,
                request=request,
                json={"type": "error", "error": {"type": "api_error", "message": "échec"}},
            )
        return httpx2.Response(200, request=request, headers={"request-id": "req_1"}, json=action)

    transport = httpx2.MockTransport(gestionnaire)
    sdk = anthropic.Anthropic(api_key="test", http_client=httpx2.Client(transport=transport))
    return sdk, compteur


def appeler(client: Client, texte: str = "bonjour"):
    return client.messages.create(
        model="claude-haiku-5-5",
        max_tokens=100,
        messages=[{"role": "user", "content": texte}],
    )


def lignes(dossier: Path):
    connexion = sqlite3.connect(dossier / "livre" / "registre.sqlite3")
    connexion.row_factory = sqlite3.Row
    try:
        return connexion.execute("SELECT * FROM appels ORDER BY id").fetchall()
    finally:
        connexion.close()


def alertes(dossier: Path) -> list[dict]:
    fichiers = list((dossier / "journal").glob("*.jsonl"))
    if not fichiers:
        return []
    return [json.loads(x) for x in fichiers[0].read_text(encoding="utf-8").splitlines()]


def test_appel_regle(tmp_path: Path) -> None:
    configurer(tmp_path)
    sdk, compteur = faux_client([reponse()])
    message = appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert message.id == "msg_test"
    assert compteur["requêtes"] == 1
    ligne = lignes(tmp_path)[0]
    assert (ligne["statut"], ligne["cout_ueur"], ligne["id_requete"]) == ("regle", 350, "req_1")


def test_plafond_aucune_requete(tmp_path: Path) -> None:
    configurer(tmp_path, plafond="0.000001")
    sdk, compteur = faux_client([reponse()])
    with pytest.raises(PlafondAtteint):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert compteur["requêtes"] == 0


def test_coupure_aucune_requete(tmp_path: Path) -> None:
    configurer(tmp_path)
    couper(tmp_path, "arrêt demandé")
    sdk, compteur = faux_client([reponse()])
    with pytest.raises(CoupeCircuit, match="arrêt demandé"):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert compteur["requêtes"] == 0


def test_non_tarifable_aucune_requete(tmp_path: Path) -> None:
    configurer(tmp_path)
    sdk, compteur = faux_client([reponse()])
    client = Client("veille", dossier=tmp_path, client_anthropic=sdk)
    with pytest.raises(NonTarifable):
        client.messages.create(
            model="claude-haiku-5-5", max_tokens=100, messages=[{"role": "user", "content": "x"}], speed="fast"
        )
    assert compteur["requêtes"] == 0
    assert lignes(tmp_path)[0]["statut"] == "refuse"


def test_configuration_absente_aucune_requete(tmp_path: Path) -> None:
    sdk, compteur = faux_client([reponse()])
    with pytest.raises(ConfigInvalide):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert compteur["requêtes"] == 0


def test_registre_corrompu_aucune_requete(tmp_path: Path) -> None:
    configurer(tmp_path)
    dossier_registre = tmp_path / "livre"
    dossier_registre.mkdir()
    (dossier_registre / "registre.sqlite3").write_text("pas sqlite", encoding="utf-8")
    sdk, compteur = faux_client([reponse()])
    with pytest.raises(RegistreIndisponible):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert compteur["requêtes"] == 0


def test_sans_reessai(tmp_path: Path) -> None:
    configurer(tmp_path)
    sdk, compteur = faux_client([500])
    with pytest.raises(anthropic.APIStatusError):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert compteur["requêtes"] == 1
    ligne = lignes(tmp_path)[0]
    assert ligne["statut"] == "incertain"
    assert ligne["cout_ueur"] == ligne["borne_ueur"]


def test_alertes_ne_masquent_pas_la_reponse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([reponse()])

    def etat_indisponible(*_args, **_kwargs):
        raise RegistreIndisponible("alerte indisponible")

    monkeypatch.setattr("livre.client.Registre.etat", etat_indisponible)
    message = appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert message.id == "msg_test"
    assert lignes(tmp_path)[0]["statut"] == "regle"


def test_alertes_ne_masquent_pas_l_erreur_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([500])

    def etat_indisponible(*_args, **_kwargs):
        raise OSError("journal indisponible")

    monkeypatch.setattr("livre.client.Registre.etat", etat_indisponible)
    with pytest.raises(anthropic.APIStatusError) as levee:
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert levee.value.status_code == 500


def test_registre_ne_masque_pas_l_erreur_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([500])

    def reglement_indisponible(*_args, **_kwargs):
        raise RegistreIndisponible("règlement indisponible")

    monkeypatch.setattr("livre.client.Registre.incertain", reglement_indisponible)
    with pytest.raises(anthropic.APIStatusError) as levee:
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert levee.value.status_code == 500


def test_seuil_100_distinct(tmp_path: Path) -> None:
    configurer(tmp_path, plafond="0.001", seuil="1.0")
    sdk, _ = faux_client([reponse({"input_tokens": 11_000, "output_tokens": 0})])
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    resumes = [a["resume"] for a in alertes(tmp_path)]
    assert sum("100 %" in resume for resume in resumes) == 2
    connexion = sqlite3.connect(tmp_path / "livre" / "registre.sqlite3")
    try:
        cles = {ligne[0] for ligne in connexion.execute("SELECT seuil FROM alertes")}
    finally:
        connexion.close()
    assert cles == {"seuil:100", "100"}


def test_mois_alerte_fige_une_seule_fois(tmp_path: Path) -> None:
    configurer(tmp_path)
    mois_vus: list[str] = []

    class RegistreFactice:
        def etat(self, *, mois: str) -> Etat:
            mois_vus.append(mois)
            return Etat(0, 9_000_000, 10_000_000, 0, None)

        def alerte_a_emettre(self, mois: str, seuil: str) -> bool:
            mois_vus.append(mois)
            return False

    client = Client("veille", dossier=tmp_path)
    client._alertes_seuils(RegistreFactice(), charger_config(tmp_path))
    assert len(mois_vus) == 2
    assert len(set(mois_vus)) == 1


def test_sans_cle_aucune_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configurer(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises((anthropic.AnthropicError, TypeError)):
        appeler(Client("veille", dossier=tmp_path))
    assert lignes(tmp_path) == []


def test_alias_canonique_accepte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configurer(tmp_path)
    chemin = tmp_path / "tarifs.yaml"
    chemin.write_text(
        """source: https://example.test
verifie_le: 2026-12-17
modeles:
  modele-canonique:
    alias: [modele-alias]
    bas: {entree: 1, sortie: 2, ecriture_5m: 1.25, ecriture_1h: 2, lecture: 0.1}
""",
        encoding="utf-8",
    )
    monkeypatch.setattr("livre.client.charger_tarifs", lambda: charger_tarifs(chemin))
    sdk, _ = faux_client([reponse(model="modele-canonique")])
    client = Client("veille", dossier=tmp_path, client_anthropic=sdk)
    client.messages.create(
        model="modele-alias",
        max_tokens=100,
        messages=[{"role": "user", "content": "bonjour"}],
    )
    assert lignes(tmp_path)[0]["statut"] == "regle"


@pytest.mark.parametrize("action,statut", [(400, "echec"), (429, "echec"), (408, "incertain"), (500, "incertain")])
def test_erreurs_http(tmp_path: Path, action: int, statut: str) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([action])
    with pytest.raises(anthropic.APIStatusError):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    ligne = lignes(tmp_path)[0]
    assert ligne["statut"] == statut
    assert ligne["cout_ueur"] == (0 if statut == "echec" else ligne["borne_ueur"])


@pytest.mark.parametrize("erreur", [httpx2.ConnectError("coupure"), httpx2.ReadTimeout("délai")])
def test_erreurs_connexion(tmp_path: Path, erreur: Exception) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([erreur])
    with pytest.raises(anthropic.APIConnectionError):
        appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert lignes(tmp_path)[0]["statut"] == "incertain"


@pytest.mark.parametrize("usage", [None, {"input_tokens": None, "output_tokens": 1}, {"input_tokens": 1, "output_tokens": None}])
def test_usage_absent_ou_none(tmp_path: Path, usage) -> None:
    configurer(tmp_path)
    corps = reponse()
    if usage is None:
        corps.pop("usage")
    else:
        corps["usage"] = usage
    sdk, _ = faux_client([corps])
    message = appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert message.id == "msg_test"
    ligne = lignes(tmp_path)[0]
    assert ligne["statut"] == "incertain"
    assert ligne["cout_ueur"] == ligne["borne_ueur"]


@pytest.mark.parametrize(
    "usage,attendu",
    [
        ({
            "input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 12,
            "cache_read_input_tokens": 4,
            "cache_creation": {"ephemeral_5m_input_tokens": 5, "ephemeral_1h_input_tokens": 7},
        }, (5, 7)),
        ({"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 12, "cache_read_input_tokens": 4}, (0, 12)),
    ],
)
def test_cache_detail(tmp_path: Path, usage: dict, attendu: tuple[int, int]) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([reponse(usage)])
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    ligne = lignes(tmp_path)[0]
    assert (ligne["jetons_cache_ecriture_5m"], ligne["jetons_cache_ecriture_1h"]) == attendu


@pytest.mark.parametrize(
    "corps",
    [
        reponse(model="autre-modele"),
        reponse({"input_tokens": 1, "output_tokens": 1, "server_tool_use": {"web_search_requests": 1, "web_fetch_requests": 0}}),
        reponse({"input_tokens": 1, "output_tokens": 1, "iterations": [{"model": "x"}]}),
        reponse({"input_tokens": 1, "output_tokens": 1, "service_tier": "batch"}),
        reponse({"input_tokens": 1, "output_tokens": 1, "speed": "fast"}),
        reponse({"input_tokens": 1, "output_tokens": 1, "inference_geo": "inconnu"}),
    ],
)
def test_reponse_anormale(tmp_path: Path, corps: dict) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([corps])
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    assert lignes(tmp_path)[0]["statut"] == "incertain"
    assert any(a["type"] == "erreur" for a in alertes(tmp_path))


def test_reponse_anormale_conserve_metadonnees_et_cout_max(tmp_path: Path) -> None:
    configurer(tmp_path)
    usage = {"input_tokens": 100_001, "output_tokens": 2}
    sdk, _ = faux_client([reponse(usage, model="autre-modele")])
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    ligne = lignes(tmp_path)[0]
    cout = cout_ueur(
        Jetons(100_001, 2, 0, 0, 0),
        charger_tarifs()["claude-haiku-5-5"],
        charger_config(tmp_path),
        False,
    )
    assert cout > ligne["borne_ueur"]
    assert ligne["cout_ueur"] == max(ligne["borne_ueur"], cout)
    assert (ligne["jetons_entree"], ligne["jetons_sortie"]) == (100_001, 2)
    assert ligne["id_requete"] == "req_1"


def test_cout_superieur_borne(tmp_path: Path) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([reponse({"input_tokens": 99_000, "output_tokens": 0})])
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    ligne = lignes(tmp_path)[0]
    assert ligne["statut"] == "regle"
    assert ligne["cout_ueur"] > ligne["borne_ueur"]
    assert any(a["type"] == "erreur" for a in alertes(tmp_path))


def test_alertes_80_100(tmp_path: Path) -> None:
    configurer(tmp_path, plafond="0.001")
    sdk, _ = faux_client([reponse({"input_tokens": 11_000, "output_tokens": 0})])
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk))
    resumes = [a["resume"] for a in alertes(tmp_path)]
    assert sum("80 %" in r for r in resumes) == 1
    assert sum("100 %" in r for r in resumes) == 1


def test_aucun_contenu_ecrit(tmp_path: Path) -> None:
    configurer(tmp_path)
    sdk, _ = faux_client([reponse()])
    marqueur = "SECRET-DE-PROMPT-UNIQUE"
    appeler(Client("veille", dossier=tmp_path, client_anthropic=sdk), marqueur)
    registre = (tmp_path / "livre" / "registre.sqlite3").read_bytes()
    assert marqueur.encode() not in registre
    for fichier in (tmp_path / "journal").glob("*.jsonl") if (tmp_path / "journal").exists() else []:
        assert marqueur not in fichier.read_text(encoding="utf-8")
