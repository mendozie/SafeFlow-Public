<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../../docs/media/safeflow-mark-dark.svg">
    <img src="../../docs/media/safeflow-mark.svg" width="72" height="72" alt="SafeFlow">
  </picture>
</p>

<h1 align="center">SafeFlow</h1>
<p align="center"><strong>Laboratoire de détection de fraude avec simulateur de banque mobile</strong></p>
<p align="center"><a href="../../README.md">Русский</a> · <a href="README.en.md">English</a> · <a href="README.zh.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.de.md">Deutsch</a> · <b>Français</b></p>
<p align="center">
  <a href="https://github.com/mendozie/SafeFlow-Public/releases"><kbd>Télécharger pour Windows</kbd></a> &nbsp;
  <a href="#start"><kbd>Lancer en local</kbd></a> &nbsp;
  <a href="#demo"><kbd>Essayer la démo</kbd></a> &nbsp;
  <a href="#results"><kbd>Résultats</kbd></a>
</p>

Effectuez un virement de test, suivez les fonds, puis retrouvez la même opération dans l’espace d’analyse. Le laboratoire permet de rejouer un flux de paiements synthétiques et de voir lesquels le détecteur signale.

![Espace client avec le solde, les bénéficiaires et l’historique des virements](../../docs/media/client.png)

<a id="demo"></a>

## Suivre un virement

Connectez-vous avec le compte `demo`. L’interface de l’application est en russe.

1. Ouvrez «Мой банк» (Client), choisissez un bénéficiaire et virez une petite somme. Une fois le paiement exécuté, vous pouvez consulter le reçu. Si une confirmation est requise, la somme reste réservée.
2. Dans «Аналитик» (Analyse), recherchez le bénéficiaire par son nom et ouvrez le virement du montant correspondant. Sa fiche présente son état, les informations disponibles au moment de l’évaluation et l’historique des actions.
3. Dans «Лаборатория» (Laboratoire), choisissez un scénario et lancez une courte série. Comparez les résultats enregistrés et examinez un événement individuel.

![File des opérations dans l’espace d’analyse](../../docs/media/analysis.png)

<a id="start"></a>

## Lancement en local

**Windows 11 x64.** Téléchargez `SafeFlow-Setup-x64.exe` depuis GitHub Releases. Installez SafeFlow pour votre compte Windows et ouvrez-le depuis le menu Démarrer. Au premier lancement, choisissez un mot de passe pour `demo`. SafeFlow prépare sa propre base PostgreSQL, puis ouvre la banque dans votre navigateur. L’installation et le laboratoire fonctionnent hors ligne. La première bêta est distribuée sans signature numérique. [Versions Windows et empreintes SHA-256](https://github.com/mendozie/SafeFlow-Public/releases)

**Lancement depuis le code source**

Prévoyez Python 3.14, Node.js 26.8.2 avec npm et PostgreSQL 18. Démarrez PostgreSQL sur votre machine. En tant qu’administrateur PostgreSQL, créez un rôle dédié et une base vide. `createuser` vous demandera le mot de passe du rôle.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Enregistrez ce mot de passe dans le fichier de mots de passe PostgreSQL pour `127.0.0.1:5432`, la base `safeflow_demo` et l’utilisateur `safeflow`. Depuis la racine du dépôt, créez et activez un environnement virtuel. [Format du fichier de mots de passe](https://www.postgresql.org/docs/18/libpq-pgpass.html)

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Installez les paquets. Lors de l’initialisation, choisissez un mot de passe distinct d’au moins 10 caractères pour les comptes de démonstration.

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Ouvrez trois terminaux à la racine du dépôt. Activez le même environnement virtuel dans les deux premiers.

| Terminal | Commande |
| --- | --- |
| 1 · API | `python -m bank.demo serve` |
| 2 · Worker | `python -m bank.demo worker` |
| 3 · Interface web | `cd design/phase1/components` → `npm ci` → `npm run dev` |

Une fois les services démarrés, ouvrez [SafeFlow](http://127.0.0.1:8790/). [Configuration de PostgreSQL, ports, B179 et vérification de l’installation](../../docs/setup.md)

<a id="results"></a>

## Résultats de l’expérience

Les nouveaux environnements de simulation financière utilisent des règles par défaut. Vous pouvez aussi activer B179, un modèle XGBoost à 179 variables construites à partir des événements antérieurs à la tentative de paiement. Dans l’expérience synthétique enregistrée, B179 a respecté les limites de contrôles superflus dans les 18 groupes obligatoires. Aucun groupe n’a satisfait l’ensemble des critères de détection. Six groupes reproduisaient exactement la condition de référence. Les performances dans une banque réelle n’ont pas été mesurées. [Données de l’expérience (JSON)](../../docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json)

## Parcourir le dépôt

- [Opérations bancaires et API](../../bank/)
- [Générateur, variables et métriques](../../safeflow/)
- [Interfaces client, analyse et laboratoire](../../design/phase1/components/src/workspace/)
- [Tests](../../tests/)

- [Architecture et carte du code (en russe)](../../docs/architecture.md)
- [Méthodes et résultats (en russe)](../../docs/phase4/README.md)
- [Signaler une vulnérabilité](../../SECURITY.md)

© mendozie · [Licence du code (Apache 2.0)](../../LICENSE) · [Mentions relatives aux tiers](../../THIRD_PARTY_NOTICES.md)
