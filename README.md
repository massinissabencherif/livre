# Le Livre

Le Livre est le garde-fou FinOps de la Forge. Il enveloppe le client synchrone
Anthropic, réserve avant chaque appel son coût maximal, refuse l'appel si le
plafond mensuel serait dépassé, puis inscrit son coût réel dans un registre
SQLite. Une CLI permet de consulter les dépenses et d'actionner un
coupe-circuit immédiat.

## Garanties de la v1

- le contrôle du plafond et la réservation sont atomiques sous SQLite, y
  compris entre plusieurs processus ;
- aucune requête n'est envoyée si le plafond est atteint, si le coupe-circuit
  est actif ou si son coût ne peut pas être borné avec certitude ;
- le SDK Anthropic est forcé à `max_retries=0` : chaque nouvelle tentative
  doit repasser par une réservation ;
- une réponse ou une erreur ambiguë est comptée au pire, jamais comme gratuite ;
- les montants sont calculés avec `Decimal` et stockés en micro-euros entiers ;
- ni les prompts ni les réponses ne sont écrits dans le registre ou le journal.

La v1 accepte uniquement `messages.create` en mode synchrone, avec des contenus
textuels et des outils personnalisés. Les médias, outils serveur, fonctions
beta, streaming, mode rapide et autres options non tarifées sont refusés.

## Installation

Python 3.12 est requis.

```console
uv sync
```

La table de tarifs versionnée est embarquée dans le paquet comme ressource.
Le dossier du labo est `~/.labo-ia` par défaut, ou la valeur de
`LABO_IA_DIR`. Les tests et intégrations peuvent aussi passer `dossier=`
explicitement.

## Configuration

Créer `~/.labo-ia/config.toml` :

```toml
[livre]
plafond_mensuel_eur = 10
seuil_alerte = 0.8
taux_usd_eur = 1.0
```

Le taux USD/EUR doit rester prudent et être relevé si le dollar approche ou
dépasse l'euro. La clé d'API Anthropic reste dans l'environnement du processus
de confiance ; elle n'est jamais stockée par le Livre.

## Bibliothèque

```python
from livre import Client

client = Client(projet="veille")
reponse = client.messages.create(
    model="claude-haiku-5-5",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Résume ce texte."}],
)
```

Les erreurs publiques sont `PlafondAtteint`, `CoupeCircuit`,
`NonTarifable`, `RegistreIndisponible` et `ConfigInvalide`.

## CLI

```console
livre etat
livre etat --json
livre journal
livre journal --jour 2026-12-17
livre couper --raison "maintenance"
livre retablir
```

Toutes les commandes acceptent `--dossier CHEMIN`, avant ou après la
sous-commande.

## Stockage et alertes

Le registre se trouve dans `livre/registre.sqlite3` sous le dossier du labo et
le coupe-circuit dans `livre/COUPE`. Les alertes à 80 %, à 100 % et celles de
dépassement de borne sont ajoutées au journal JSONL quotidien du labo. Une
panne du journal n'empêche pas un appel déjà autorisé ; une panne du registre
ou de la configuration ferme au contraire le système par défaut.

## Limite de l'approche

Cette bibliothèque protège le code de confiance qui l'utilise et qui détient
la clé d'API. Elle ne peut pas empêcher un autre code du même processus
d'appeler directement Anthropic ou d'altérer des fichiers auxquels il a accès.
Avant de donner un accès API à du code produit par un agent, la conception
prévoit un mandataire local séparé, seul détenteur de la clé et du registre,
sous un compte système dédié.

## Tests

La suite utilise exclusivement `httpx2.MockTransport` et ne fait aucun appel
réseau :

```console
python -m pytest -q
```
