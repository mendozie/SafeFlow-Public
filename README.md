<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/safeflow-mark-dark.svg">
    <img src="docs/media/safeflow-mark.svg" width="72" height="72" alt="SafeFlow">
  </picture>
</p>

<h1 align="center">SafeFlow</h1>
<p align="center"><strong>Антифрод-лаборатория с симулятором мобильного банка</strong></p>
<p align="center"><b>Русский</b> · <a href="docs/i18n/README.en.md">English</a> · <a href="docs/i18n/README.zh.md">简体中文</a> · <a href="docs/i18n/README.es.md">Español</a> · <a href="docs/i18n/README.de.md">Deutsch</a> · <a href="docs/i18n/README.fr.md">Français</a></p>
<p align="center">
  <a href="#start"><kbd>Запустить локально</kbd></a> &nbsp;
  <a href="#demo"><kbd>Пройти демо</kbd></a> &nbsp;
  <a href="#results"><kbd>Результаты</kbd></a>
</p>

Отправьте учебный перевод, проследите за движением денег и откройте ту же операцию в кабинете аналитика. В лаборатории можно повторить поток синтетических платежей и посмотреть, какие операции отметил детектор.

![Экран клиента с балансом, получателями и историей переводов](docs/media/client.png)

<a id="demo"></a>

## Один перевод глазами клиента и аналитика

Войдите под учебной учётной записью `demo`. Интерфейс стенда на русском языке.

1. Откройте «Мой банк», выберите получателя и отправьте небольшую сумму. У исполненной операции появится квитанция. Если перевод требует подтверждения, сумма останется в резерве.
2. В разделе «Аналитик» найдите получателя по имени и откройте перевод с нужной суммой. В карточке видны состояние платежа, сведения на момент проверки и история действий.
3. Откройте «Лаборатория», выберите сценарий и запустите короткую серию. Сравните результаты сохранённых запусков и откройте отдельное событие.

![Очередь операций в кабинете аналитика](docs/media/analysis.png)

<a id="start"></a>

## Локальный запуск

Понадобятся Python 3.14, Node.js 26.8.2 с npm и PostgreSQL 18. Запустите PostgreSQL на своём компьютере. Из-под администратора PostgreSQL создайте отдельную роль и пустую базу. Команда `createuser` запросит пароль новой роли.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Сохраните пароль роли в файле паролей PostgreSQL для `127.0.0.1:5432`, базы `safeflow_demo` и пользователя `safeflow`. В корне проекта создайте виртуальное окружение и активируйте его. [Формат файла паролей](https://www.postgresql.org/docs/18/libpq-pgpass.html)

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

Установите пакеты и задайте при инициализации отдельный пароль для учебных пользователей (от 10 символов).

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Откройте три терминала из корня проекта. В первых двух активируйте то же виртуальное окружение.

| Терминал | Команда |
| --- | --- |
| 1 · API | `python -m bank.demo serve` |
| 2 · Worker | `python -m bank.demo worker` |
| 3 · Веб-интерфейс | `cd design/phase1/components` → `npm ci` → `npm run dev` |

После старта откройте [SafeFlow](http://127.0.0.1:8790/). [Настройка PostgreSQL, смена порта, подключение B179 и проверка установки](docs/setup.md)

<a id="results"></a>

## Что показал эксперимент

По умолчанию новая финансовая песочница работает на правилах. Отдельно можно включить B179, модель XGBoost на 179 признаках истории до попытки платежа. В сохранённом опыте B179 уложился в лимиты лишних проверок во всех 18 обязательных группах. Ни одна группа не прошла все критерии обнаружения. Шесть групп точно повторяют исходное условие. Данные синтетические. Эффективность в реальном банке не измерялась. [Данные эксперимента (JSON)](docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json)

## Карта проекта

- [Банковские операции и API](bank/)
- [Генератор, признаки и метрики](safeflow/)
- [Клиент, аналитик и лаборатория](design/phase1/components/src/workspace/)
- [Тесты](tests/)

- [Архитектура и карта кода](docs/architecture.md)
- [Методика и результаты опытов](docs/phase4/README.md)
- [Сообщить об уязвимости](SECURITY.md)

© mendozie · [Лицензия на код (Apache 2.0)](LICENSE) · [Сторонние материалы](THIRD_PARTY_NOTICES.md)
