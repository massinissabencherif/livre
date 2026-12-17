import json

import anthropic
import pytest

from livre.controle import preparer
from livre.config import ConfigLivre
from livre.erreurs import NonTarifable
from livre.tarifs import borne_ueur, charger_tarifs
from decimal import Decimal


TARIFS = charger_tarifs()


def params_valides(**ajouts):
    params = {
        "model": "claude-haiku-5-5",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "bonjour"}]}],
    }
    params.update(ajouts)
    return params


@pytest.mark.parametrize(
    "nom",
    [
        "extra_body", "extra_headers", "extra_query", "betas", "speed", "fallbacks",
        "service_tier", "inference_geo", "container", "mcp_servers", "context_management",
        "stream", "max_retries", "invente",
    ],
)
def test_parametres_refuses(nom: str) -> None:
    with pytest.raises(NonTarifable):
        preparer(params_valides(**{nom: True}), TARIFS)


@pytest.mark.parametrize(
    "bloc",
    [
        {"type": "image", "source": {"type": "base64", "data": "x"}},
        {"type": "document", "source": {"type": "text", "data": "x"}},
        {"type": "search_result", "content": []},
        {"type": "container_upload", "file_id": "x"},
        {"type": "text", "text": "x", "source": {"type": "url", "url": "https://x"}},
        {"type": "text", "text": "x", "source": {"type": "file", "file_id": "x"}},
        {"type": "inconnu", "data": "x"},
    ],
)
@pytest.mark.parametrize("emplacement", ["messages", "system", "tool_result"])
def test_blocs_refuses(bloc: dict, emplacement: str) -> None:
    if emplacement == "messages":
        params = params_valides(messages=[{"role": "user", "content": [bloc]}])
    elif emplacement == "system":
        params = params_valides(system=[bloc])
    else:
        params = params_valides(messages=[{
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "id", "content": [bloc]}],
        }])
    with pytest.raises(NonTarifable):
        preparer(params, TARIFS)


def test_outils_serveur_refuses() -> None:
    for type_outil in ("web_search_20260318", "code_execution_20260521"):
        with pytest.raises(NonTarifable):
            preparer(params_valides(tools=[{"type": type_outil, "name": "x"}]), TARIFS)
    assert preparer(params_valides(tools=[{"name": "x", "input_schema": {}}]), TARIFS).marge == 4000
    assert preparer(params_valides(tools=[{"type": "custom", "name": "x"}]), TARIFS).marge == 4000


def test_requete_valide() -> None:
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "bonjour"},
            {"type": "tool_use", "id": "x", "name": "outil", "input": {}},
            {"type": "tool_result", "tool_use_id": "x", "content": "ok"},
            {"type": "thinking", "thinking": "raisonnement", "signature": "s"},
        ],
    }]
    params = params_valides(messages=messages, system="système", tool_choice={"type": "auto"})
    requete = preparer(params, TARIFS)
    attendu = json.dumps(
        {"system": "système", "messages": messages, "tools": None, "tool_choice": {"type": "auto"}},
        ensure_ascii=False,
        sort_keys=True,
    )
    assert requete.octets == len(attendu.encode("utf-8"))
    assert requete.marge == 2000


def test_output_config_compte_dans_borne() -> None:
    schema = {"type": "string", "description": "x" * 150_000}
    requete = preparer(
        params_valides(output_config={"format": {"type": "json_schema", "schema": schema}}),
        TARIFS,
    )
    assert requete.octets >= 150_000
    tarif = TARIFS["claude-haiku-5-5"]
    cfg = ConfigLivre(10_000_000, Decimal("0.8"), Decimal("1.0"))
    assert borne_ueur(requete.octets, requete.marge, 0, tarif, cfg) >= 100_000


def test_objets_du_sdk_acceptes() -> None:
    bloc = anthropic.types.TextBlock(type="text", text="bonjour")
    requete = preparer(
        params_valides(messages=[{"role": "user", "content": [bloc]}]), TARIFS
    )
    assert requete.octets > 0


def test_parametre_accepte_non_serialisable_refuse() -> None:
    with pytest.raises(NonTarifable):
        preparer(params_valides(metadata={"objet": object()}), TARIFS)


@pytest.mark.parametrize(
    "modification",
    [
        {"max_tokens": None}, {"max_tokens": 0}, {"max_tokens": 1.5},
        {"messages": []}, {"model": "modele-inconnu"},
    ],
)
def test_max_tokens_et_messages_invalides(modification: dict) -> None:
    with pytest.raises(NonTarifable):
        preparer(params_valides(**modification), TARIFS)
