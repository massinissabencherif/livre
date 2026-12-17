"""Client Anthropic gardé par le Livre."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import anthropic

from .alertes import ecrire_alerte
from .config import ConfigLivre, charger_config, dossier_labo
from .controle import Requete, preparer
from .coupe import lire_coupe
from .erreurs import NonTarifable, RegistreIndisponible
from .registre import Etat, Registre
from .tarifs import Jetons, borne_ueur, charger_tarifs, cout_ueur


def _entier_requis(valeur: Any) -> int:
    if isinstance(valeur, bool) or not isinstance(valeur, int) or valeur < 0:
        raise ValueError("Compteur requis absent")
    return valeur


def _entier_optionnel(valeur: Any) -> int:
    if valeur is None:
        return 0
    return _entier_requis(valeur)


def _extraire_jetons(usage: Any) -> Jetons:
    if usage is None:
        raise ValueError("Usage absent")
    entree = _entier_requis(getattr(usage, "input_tokens", None))
    sortie = _entier_requis(getattr(usage, "output_tokens", None))
    lecture = _entier_optionnel(getattr(usage, "cache_read_input_tokens", None))
    total_ecriture = _entier_optionnel(getattr(usage, "cache_creation_input_tokens", None))
    detail = getattr(usage, "cache_creation", None)
    if detail is None:
        ecriture_5m = 0
        ecriture_1h = total_ecriture
    else:
        ecriture_5m = _entier_optionnel(
            getattr(detail, "ephemeral_5m_input_tokens", None)
        )
        ecriture_1h = _entier_optionnel(
            getattr(detail, "ephemeral_1h_input_tokens", None)
        )
        ecriture_1h += max(0, total_ecriture - ecriture_5m - ecriture_1h)
    return Jetons(entree, sortie, ecriture_5m, ecriture_1h, lecture)


def _objet_non_nul(valeur: Any) -> bool:
    if valeur is None:
        return False
    if hasattr(valeur, "model_dump"):
        valeur = valeur.model_dump()
    if isinstance(valeur, dict):
        return any(_objet_non_nul(v) for v in valeur.values())
    if isinstance(valeur, (list, tuple)):
        return bool(valeur)
    if isinstance(valeur, (int, float, Decimal)):
        return valeur != 0
    return bool(valeur)


def _euros(ueur: int) -> str:
    valeur = (Decimal(ueur) / Decimal(1_000_000)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return f"{valeur:.2f}".replace(".", ",")


class _Messages:
    def __init__(self, client: "Client") -> None:
        self._client = client

    def create(self, **params: Any) -> anthropic.types.Message:
        return self._client._create(params)


class Client:
    def __init__(
        self,
        projet: str,
        *,
        dossier: Path | None = None,
        client_anthropic: anthropic.Anthropic | None = None,
    ) -> None:
        self.projet = projet
        self.dossier = dossier_labo(dossier)
        self._client_anthropic = client_anthropic
        self.messages = _Messages(self)

    def _sdk(self) -> anthropic.Anthropic:
        if self._client_anthropic is None:
            self._client_anthropic = anthropic.Anthropic()
        return self._client_anthropic

    def _alerte_critique(self, resume: str) -> None:
        try:
            ecrire_alerte(self.dossier, "erreur", resume, self.projet)
        except OSError:
            pass

    def _alertes_seuils(self, registre: Registre, cfg: ConfigLivre) -> None:
        try:
            mois = datetime.now(timezone.utc).strftime("%Y-%m")
            etat_courant = registre.etat(mois=mois)
            plafond = cfg.plafond_ueur
            seuil_pct = int((cfg.seuil_alerte * 100).to_integral_value())
            if Decimal(etat_courant.mois_ueur) >= Decimal(plafond) * cfg.seuil_alerte:
                cle = f"seuil:{seuil_pct}"
                if registre.alerte_a_emettre(mois, cle):
                    ecrire_alerte(
                        self.dossier,
                        "message",
                        f"Livre : {seuil_pct} % du plafond mensuel atteint "
                        f"({_euros(etat_courant.mois_ueur)} € sur {_euros(plafond)} €)",
                        self.projet,
                    )
            if (
                etat_courant.mois_ueur >= plafond
                and registre.alerte_a_emettre(mois, "100")
            ):
                ecrire_alerte(
                    self.dossier,
                    "erreur",
                    f"Livre : 100 % du plafond mensuel atteint "
                    f"({_euros(etat_courant.mois_ueur)} € sur {_euros(plafond)} €)",
                    self.projet,
                )
        except (RegistreIndisponible, OSError):
            pass

    def _create(self, params: dict[str, Any]) -> anthropic.types.Message:
        cfg = charger_config(self.dossier)
        registre = Registre(self.dossier)
        tarifs = charger_tarifs()
        try:
            requete = preparer(params, tarifs)
        except NonTarifable as exc:
            modele = params.get("model")
            registre.refuser(
                self.projet,
                modele if isinstance(modele, str) else "",
                str(exc),
            )
            raise
        borne = borne_ueur(
            requete.octets, requete.marge, requete.max_tokens, requete.tarif, cfg
        )
        sdk = self._sdk().with_options(max_retries=0)
        sdk._validate_headers(sdk.default_headers, frozenset())
        identifiant = registre.reserver(
            self.projet, requete.modele, borne, cfg.plafond_ueur
        )
        try:
            response = sdk.messages.create(**params)
        except anthropic.APIStatusError as exc:
            try:
                if 400 <= exc.status_code < 500 and exc.status_code != 408:
                    registre.echouer(identifiant, f"Erreur HTTP {exc.status_code}")
                else:
                    registre.incertain(identifiant, f"Erreur HTTP {exc.status_code}", borne)
                    self._alertes_seuils(registre, cfg)
            except Exception:
                pass
            raise
        except anthropic.APIConnectionError:
            try:
                registre.incertain(identifiant, "Erreur de connexion ou délai dépassé", borne)
                self._alertes_seuils(registre, cfg)
            except Exception:
                pass
            raise
        except Exception:
            try:
                registre.incertain(identifiant, "Issue de l’appel indéterminée", borne)
                self._alertes_seuils(registre, cfg)
            except Exception:
                pass
            raise

        usage = getattr(response, "usage", None)
        try:
            jetons = _extraire_jetons(usage)
        except (TypeError, ValueError):
            registre.incertain(identifiant, "Réponse sans usage exploitable", borne)
            self._alertes_seuils(registre, cfg)
            return response

        geo_us = getattr(usage, "inference_geo", None) == "us"
        cout = cout_ueur(jetons, requete.tarif, cfg, geo_us)
        tier = getattr(usage, "service_tier", None)
        geo = getattr(usage, "inference_geo", None)
        speed = getattr(usage, "speed", None)
        id_requete = getattr(response, "_request_id", None)
        anormale = (
            getattr(response, "model", None) not in (requete.modele, requete.tarif.modele)
            or _objet_non_nul(getattr(usage, "server_tool_use", None))
            or getattr(usage, "iterations", None) is not None
            or tier not in (None, "standard")
            or geo not in (None, "global", "us")
            or speed not in (None, "standard")
        )
        if anormale:
            registre.incertain(
                identifiant,
                "Réponse Anthropic anormale ou non tarifable avec certitude",
                max(borne, cout),
                jetons=jetons,
                id_requete=id_requete,
            )
            self._alerte_critique("Livre : réponse Anthropic anormale, coût compté au pire")
        else:
            registre.regler(identifiant, cout, jetons, id_requete)
            if cout > borne:
                self._alerte_critique(
                    f"Livre : coût réel supérieur à la borne ({_euros(cout)} € sur {_euros(borne)} €)"
                )
        self._alertes_seuils(registre, cfg)
        return response


def etat(dossier: Path | None = None) -> Etat:
    racine = dossier_labo(dossier)
    cfg = charger_config(racine)
    if not (racine / "livre" / "registre.sqlite3").exists():
        try:
            coupe = lire_coupe(racine)
        except OSError as exc:
            raise RegistreIndisponible("Coupe-circuit illisible") from exc
        return Etat(0, 0, cfg.plafond_ueur, 0, coupe)
    return Registre(racine).etat()
