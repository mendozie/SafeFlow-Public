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
  <a href="https://mendozie.github.io/SafeFlow-Public/"><kbd>Essayer la démo</kbd></a> &nbsp;
  <a href="#results"><kbd>Résultats</kbd></a>
</p>

Effectuez un virement de test, suivez les fonds, puis retrouvez la même opération dans l’espace d’analyse. Le laboratoire permet de rejouer un flux de paiements synthétiques et de voir lesquels le détecteur signale.

![Espace client avec le solde, les bénéficiaires et l’historique des virements](../../docs/media/client.png)

<a id="demo"></a>

## Suivre un virement

Dans la [démo en ligne](https://mendozie.github.io/SafeFlow-Public/), ouvrez «Переводы» (Virements), choisissez un bénéficiaire et envoyez une petite somme. Le reçu permet de retrouver le même virement dans l’espace d’analyse et de consulter le motif de la décision. Vous pouvez aussi consulter le relevé de carte de crédit ou comparer les détecteurs dans le laboratoire. La démo est accessible sans inscription. Recharger la page la réinitialise.

Pour suivre les étapes ci-dessous sur votre installation locale, connectez-vous avec le compte `demo`. L’interface est en russe.

1. Ouvrez «Мой банк» (Client), choisissez un bénéficiaire et virez une petite somme. Une fois le paiement exécuté, vous pouvez consulter le reçu. Si une confirmation est requise, la somme reste réservée.
2. Dans «Аналитик» (Analyse), recherchez le bénéficiaire par son nom et ouvrez le virement du montant correspondant. Sa fiche présente son état, les informations disponibles au moment de l’évaluation et l’historique des actions.
3. Dans «Лаборатория» (Laboratoire), choisissez un scénario et lancez une courte série. Comparez les résultats enregistrés et examinez un événement individuel.

![File des opérations dans l’espace d’analyse](../../docs/media/analysis.png)

<a id="start"></a>

## Lancement en local

**Windows 11 x64.** Téléchargez [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe) et lancez-le avec votre compte Windows. Le programme d’installation contient Python, PostgreSQL et l’interface de la banque. Ouvrez SafeFlow depuis le menu Démarrer et choisissez un mot de passe pour `demo`. SafeFlow prépare la base de données et ouvre la banque dans votre navigateur. La bêta `v0.1.0-beta.2` est distribuée sans signature numérique. [Notes de version](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2) · [Empreinte SHA-256](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256)

Cliquez sur «Остановить стенд» pour arrêter le laboratoire. L’historique est conservé dans `%LOCALAPPDATA%\SafeFlow`. Fermez la fenêtre de SafeFlow avant une mise à jour. Pour essayer B179, cochez l’option dans la fenêtre de lancement, redémarrez le laboratoire et créez un nouveau bac à sable financier.

**Lancement depuis le code source**

Prévoyez Python 3.14.10, Node.js 26.8.2 avec npm et PostgreSQL 18. Vérifiez la version de Python avec `py -3.14 --version` sous Windows ou `python3.14 --version` sous Linux et macOS.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

Démarrez PostgreSQL et vérifiez les outils dans le même terminal. Si PowerShell bloque `npm.ps1`, utilisez `npm.cmd`.

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

Lorsque `pg_isready` affiche `accepting connections`, créez un rôle et une base vide avec le compte d’administration de PostgreSQL. Si vous utilisez un port différent de `5432`, définissez `PGPORT` dans ce terminal et dans les deux terminaux du backend. `createuser` vous demande le mot de passe du nouveau rôle.

Si le rôle et la base du laboratoire existent déjà, passez à la vérification de la connexion.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Enregistrez le mot de passe dans le [fichier de mots de passe PostgreSQL](https://www.postgresql.org/docs/18/libpq-pgpass.html) pour l’hôte `127.0.0.1`, le port choisi, la base `safeflow_demo` et le rôle `safeflow`. Vérifiez que la connexion s’établit sans saisie de mot de passe.

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

Le résultat doit afficher `safeflow_demo`, `safeflow` et la version `18.x` du serveur. Créez ensuite un environnement virtuel à la racine du dépôt et activez-le.

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Si PowerShell bloque l’activation, utilisez `.\.venv\Scripts\python.exe` à la place de `python` dans les deux terminaux du backend.

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Installez les paquets. Lors de l’initialisation, choisissez un mot de passe d’au moins 10 caractères pour `demo`. Les autres comptes reçoivent chacun un mot de passe aléatoire.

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

Une fois les services démarrés, ouvrez [SafeFlow](http://127.0.0.1:8790/). [Configuration de PostgreSQL, ports, B179 et vérification de l’installation (en anglais)](../../docs/setup.md)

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
