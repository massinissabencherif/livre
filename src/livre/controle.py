"""Validation en liste blanche des requêtes Anthropic tarifables."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .erreurs import NonTarifable
from .tarifs import Tarif


PARAMETRES_ACCEPTES = {
    "model", "max_tokens", "messages", "system", "stop_sequences", "metadata", "tools",
    "tool_choice", "thinking", "output_config", "cache_control", "temperature", "top_p", "top_k",
}
TYPES_BLOCS_ACCEPTES = {
    "text", "tool_use", "tool_result", "thinking", "redacted_thinking",
}


@dataclass(frozen=True)
class Requete:
    modele: str
    tarif: Tarif
    octets: int
    marge: int
    max_tokens: int


def _normaliser(valeur: Any) -> Any:
    if hasattr(valeur, "model_dump") and callable(valeur.model_dump):
        valeur = valeur.model_dump()
    if isinstance(valeur, dict):
        return {cle: _normaliser(v) for cle, v in valeur.items()}
    if isinstance(valeur, (list, tuple)):
        return [_normaliser(v) for v in valeur]
    return valeur


def _interdire_source(bloc: dict[str, Any]) -> None:
    source = bloc.get("source")
    if source is not None:
        raise NonTarifable("Source externe ou média non tarifable")
    if "file_id" in bloc:
        raise NonTarifable("Fichier externe non tarifable")


def _valider_bloc(bloc: Any, *, dans_tool_result: bool = False) -> None:
    if not isinstance(bloc, dict):
        raise NonTarifable("Bloc de contenu invalide")
    _interdire_source(bloc)
    type_bloc = bloc.get("type")
    if type_bloc not in TYPES_BLOCS_ACCEPTES:
        raise NonTarifable("Type de bloc non tarifable")
    if dans_tool_result and type_bloc != "text":
        raise NonTarifable("Le résultat d'outil doit être textuel")
    if type_bloc == "tool_result":
        contenu = bloc.get("content", "")
        if isinstance(contenu, str):
            return
        if not isinstance(contenu, list):
            raise NonTarifable("Résultat d'outil non textuel")
        for sous_bloc in contenu:
            _valider_bloc(sous_bloc, dans_tool_result=True)


def _valider_contenu(contenu: Any) -> None:
    if isinstance(contenu, str):
        return
    if not isinstance(contenu, list):
        raise NonTarifable("Contenu invalide")
    for bloc in contenu:
        _valider_bloc(bloc)


def _valider_messages(messages: Any) -> None:
    if not isinstance(messages, list) or not messages:
        raise NonTarifable("messages doit être une liste non vide")
    for message in messages:
        if not isinstance(message, dict) or "content" not in message:
            raise NonTarifable("Message invalide")
        _valider_contenu(message["content"])


def _valider_outils(outils: Any) -> None:
    if outils is None:
        return
    if not isinstance(outils, list):
        raise NonTarifable("Liste d'outils invalide")
    for outil in outils:
        if not isinstance(outil, dict) or outil.get("type", "custom") != "custom":
            raise NonTarifable("Outil serveur non tarifable")


def preparer(params: dict, tarifs: dict[str, Tarif]) -> Requete:
    inconnus = set(params) - PARAMETRES_ACCEPTES
    if inconnus:
        raise NonTarifable("Paramètre de requête non tarifable")
    normalises = _normaliser(params)
    try:
        json.dumps(normalises, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError, OverflowError) as exc:
        raise NonTarifable("Requête non sérialisable") from exc
    modele = normalises.get("model")
    if not isinstance(modele, str) or modele not in tarifs:
        raise NonTarifable("Modèle inconnu ou sans tarif exact")
    max_tokens = normalises.get("max_tokens")
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
        raise NonTarifable("max_tokens doit être un entier strictement positif")
    _valider_messages(normalises.get("messages"))
    systeme = normalises.get("system")
    if systeme is not None:
        _valider_contenu(systeme)
    outils = normalises.get("tools")
    _valider_outils(outils)
    a_mesurer = {
        "system": systeme,
        "messages": normalises["messages"],
        "tools": outils,
        "tool_choice": normalises.get("tool_choice"),
    }
    if "output_config" in normalises:
        a_mesurer["output_config"] = normalises["output_config"]
    serie = json.dumps(a_mesurer, ensure_ascii=False, sort_keys=True)
    return Requete(
        modele=modele,
        tarif=tarifs[modele],
        octets=len(serie.encode("utf-8")),
        marge=4000 if outils else 2000,
        max_tokens=max_tokens,
    )
