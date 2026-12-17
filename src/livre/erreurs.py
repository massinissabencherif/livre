"""Erreurs publiques du Livre."""


class ErreurLivre(Exception):
    """Erreur de base du Livre."""


class PlafondAtteint(ErreurLivre):
    """Le plafond mensuel ne permet pas la réservation."""


class CoupeCircuit(ErreurLivre):
    """Le coupe-circuit est actif."""


class NonTarifable(ErreurLivre):
    """La requête ne peut pas être tarifée sûrement."""


class RegistreIndisponible(ErreurLivre):
    """Le registre n'est pas utilisable de façon sûre."""


class ConfigInvalide(RegistreIndisponible):
    """La configuration est absente ou invalide."""
