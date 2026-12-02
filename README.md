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
  <a href="https://github.com/mendozie/SafeFlow-Public/releases"><kbd>Скачать для Windows</kbd></a> &nbsp;
  <a href="#start"><kbd>Запустить локально</kbd></a> &nbsp;
  <a href="https://mendozie.github.io/SafeFlow-Public/"><kbd>Открыть демо в браузере</kbd></a> &nbsp;
  <a href="#results"><kbd>Результаты</kbd></a>
</p>

Отправьте учебный перевод, проследите за движением денег и откройте ту же операцию в кабинете аналитика. В лаборатории можно повторить поток синтетических платежей и посмотреть, какие операции отметил детектор.

![Экран клиента с балансом, получателями и историей переводов](docs/media/client.png)

<a id="demo"></a>

## Один перевод глазами клиента и аналитика

В [браузерном демо](https://mendozie.github.io/SafeFlow-Public/) откройте «Переводы», выберите учебного получателя и отправьте деньги. Из квитанции можно перейти к той же операции у аналитика и посмотреть основание решения. В «Моём банке» также доступны история и выписка по кредитной карте, а в «Лаборатории» можно сравнить детекторы на учебных данных. Регистрация не нужна. При перезагрузке страницы демо возвращается в исходное состояние.

Чтобы пройти тот же путь на локальном стенде и запустить лабораторию, войдите под учебной учётной записью `demo`.

1. Откройте «Мой банк», выберите получателя и отправьте небольшую сумму. У исполненной операции появится квитанция. Если перевод требует подтверждения, сумма останется в резерве.
2. В разделе «Аналитик» найдите получателя по имени и откройте перевод с нужной суммой. В карточке видны состояние платежа, сведения на момент проверки и история действий.
3. Откройте «Лаборатория», выберите сценарий и запустите короткую серию. Сравните результаты сохранённых запусков и откройте отдельное событие.

![Очередь операций в кабинете аналитика](docs/media/analysis.png)

<a id="start"></a>

## Локальный запуск

### Windows 11 x64

Скачайте [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe) и запустите его под своей учётной записью Windows. В установщик уже входят Python, PostgreSQL и банковский интерфейс. Откройте **SafeFlow** из меню «Пуск» и при первом запуске задайте пароль для пользователя `demo`. Стенд сам подготовит базу и откроет банк в браузере. Бета `v0.1.0-beta.2` выпущена без цифровой подписи. [Описание и проверка выпуска](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2) · [Контрольная сумма SHA-256](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256)

Кнопка «Остановить стенд» завершает работу банка и его экземпляра PostgreSQL. Следующий запуск открывает прежнюю историю. Данные хранятся в `%LOCALAPPDATA%\SafeFlow`. Перед обновлением закройте окно **SafeFlow**. Чтобы попробовать B179, включите его в окне запуска, перезапустите стенд и создайте новую финансовую песочницу.

### Запуск из исходников

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

#### Проверьте окружение

До установки зависимостей проверьте Python командой `py -3.14 --version` в Windows или `python3.14 --version` в Linux и macOS. Нужен Python 3.14.10. Если вы установили его отдельно и команда не найдена, вызовите этот интерпретатор по полному пути. Используйте его же для создания `.venv`.

Проверьте остальные инструменты в том же терминале. В PowerShell используйте `npm.cmd` вместо `npm`, если запуск `npm.ps1` заблокирован.

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

Ожидаемые версии - Node.js `v26.8.2`, npm `11.19.1` и PostgreSQL `18.x`. Если команда не найдена, установите нужную версию и добавьте каталог с исполняемыми файлами в `PATH` терминала. Для PostgreSQL это каталог `bin`. [Python](https://www.python.org/downloads/) · [Node.js](https://nodejs.org/dist/v26.8.2/) · [PostgreSQL](https://www.postgresql.org/download/)

`pg_isready` должен ответить `accepting connections`. Если сервер не отвечает, запустите PostgreSQL и сверьте порт. По умолчанию стенд использует `5432`. Для другого порта, например `55432`, выполните `$env:PGPORT = '55432'` в PowerShell или `export PGPORT=55432` в Linux и macOS. Повторите проверку и задайте тот же порт в каждом терминале Python.

#### Подготовьте базу и запустите стенд

При первом запуске создайте отдельную роль и пустую базу от имени администратора PostgreSQL. Команда `createuser` запросит пароль новой роли. Если роль `safeflow` и база `safeflow_demo` уже созданы для стенда, сразу переходите к проверке подключения.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Сохраните пароль роли в файле `%APPDATA%\postgresql\pgpass.conf` (Windows) или `~/.pgpass` (Linux и macOS, права `0600`). Укажите хост `127.0.0.1`, порт сервера, базу `safeflow_demo` и роль `safeflow`. Проверьте, что вход проходит без запроса пароля. [Формат файла паролей PostgreSQL](https://www.postgresql.org/docs/18/libpq-pgpass.html)

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

В ответе должны быть `safeflow_demo`, `safeflow` и версия сервера `18.x`. При ошибке входа сверьте запись в файле паролей с ролью, базой и портом. После успешной проверки создайте виртуальное окружение в корне проекта.

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Если PowerShell блокирует `Activate.ps1`, во всех следующих командах из корня проекта замените `python` на `.\.venv\Scripts\python.exe`. Это работает в каждом терминале без активации окружения.

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Установите пакеты и задайте при инициализации пароль для пользователя `demo` (от 10 символов). Для остальных учебных пользователей стенд создаст отдельные случайные пароли.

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

После старта откройте [SafeFlow](http://127.0.0.1:8790/). [Настройка PostgreSQL, смена порта, подключение B179 и проверка установки (на английском)](docs/setup.md)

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
