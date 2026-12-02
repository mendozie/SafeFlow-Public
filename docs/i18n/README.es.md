<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../../docs/media/safeflow-mark-dark.svg">
    <img src="../../docs/media/safeflow-mark.svg" width="72" height="72" alt="SafeFlow">
  </picture>
</p>

<h1 align="center">SafeFlow</h1>
<p align="center"><strong>Laboratorio antifraude con un simulador de banca móvil</strong></p>
<p align="center"><a href="../../README.md">Русский</a> · <a href="README.en.md">English</a> · <a href="README.zh.md">简体中文</a> · <b>Español</b> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a></p>
<p align="center">
  <a href="https://github.com/mendozie/SafeFlow-Public/releases"><kbd>Descargar para Windows</kbd></a> &nbsp;
  <a href="#start"><kbd>Ejecutar en local</kbd></a> &nbsp;
  <a href="https://mendozie.github.io/SafeFlow-Public/"><kbd>Probar la demo</kbd></a> &nbsp;
  <a href="#results"><kbd>Resultados</kbd></a>
</p>

Envía una transferencia de prueba, sigue el dinero y abre la misma operación en el panel de análisis. El laboratorio permite reproducir un flujo de pagos sintéticos y ver cuáles marca el detector.

![Panel del cliente con el saldo, los destinatarios y el historial de transferencias](../../docs/media/client.png)

<a id="demo"></a>

## Sigue una transferencia

En la [demo web](https://mendozie.github.io/SafeFlow-Public/), abre «Переводы» (Transferencias), elige un destinatario y envía un pago de prueba. Desde el comprobante puedes abrir ese mismo pago en el panel del analista y consultar el motivo de la decisión. También puedes ver el extracto de la tarjeta de crédito o comparar detectores en el laboratorio. Puedes entrar sin registrarte. Al recargar la página, la demo vuelve a su estado inicial.

Para seguir los pasos en tu instalación local, inicia sesión con la cuenta `demo`. La interfaz está en ruso.

1. Abre «Мой банк» (Cliente), elige un destinatario y envía un importe pequeño. Cuando el pago se liquide, podrás ver el comprobante. Si requiere confirmación, el dinero quedará retenido.
2. En «Аналитик» (Análisis), busca al destinatario por su nombre y abre la transferencia del importe correspondiente. Abre el detalle para ver su estado, la información disponible al evaluarla y el historial de acciones.
3. En «Лаборатория» (Laboratorio), elige un escenario y ejecuta una serie corta. Compara los resultados guardados y examina un evento concreto.

![Cola de operaciones en el panel de análisis](../../docs/media/analysis.png)

<a id="start"></a>

## Ejecución en local

**Windows 11 x64.** Descarga [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe) y ejecútalo con tu cuenta de Windows. El instalador incluye Python, PostgreSQL y la interfaz del banco. Abre SafeFlow desde el menú Inicio y elige una contraseña para `demo`. SafeFlow prepara la base de datos y abre el banco en el navegador. La beta `v0.1.0-beta.2` se distribuye sin firma digital. [Notas de la versión](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2) · [Suma de verificación SHA-256](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256)

Pulsa «Остановить стенд» para detener el laboratorio. El historial se guarda en `%LOCALAPPDATA%\SafeFlow`. Cierra la ventana de SafeFlow antes de actualizar. Para probar B179, actívalo en la ventana de inicio, reinicia el laboratorio y crea un nuevo entorno de simulación financiera.

**Ejecución desde el código fuente**

Necesitas Python 3.14.10, Node.js 26.8.2 con npm y PostgreSQL 18. Comprueba la versión de Python con `py -3.14 --version` en Windows o `python3.14 --version` en Linux y macOS.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

Inicia PostgreSQL y comprueba las herramientas en la misma terminal. Si PowerShell bloquea `npm.ps1`, usa `npm.cmd`.

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

Cuando `pg_isready` muestre `accepting connections`, crea un rol y una base de datos vacía con la cuenta de administración de PostgreSQL. Si usas un puerto distinto de `5432`, define `PGPORT` en esta terminal y en las dos del backend. `createuser` te pedirá la contraseña del nuevo rol.

Si el rol y la base de datos del laboratorio ya existen, pasa a la comprobación de la conexión.

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Guarda la contraseña en el [archivo de contraseñas de PostgreSQL](https://www.postgresql.org/docs/18/libpq-pgpass.html) con el host `127.0.0.1`, el puerto que utilices, la base `safeflow_demo` y el rol `safeflow`. Comprueba que puedes conectarte sin que se te pida la contraseña.

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

El resultado debe mostrar `safeflow_demo`, `safeflow` y la versión `18.x` del servidor. Después, crea y activa un entorno virtual en la raíz del repositorio.

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Si PowerShell bloquea la activación, usa `.\.venv\Scripts\python.exe` en lugar de `python` en las dos terminales del backend.

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

Instala los paquetes. Durante la inicialización, elige una contraseña de al menos 10 caracteres para `demo`. Las demás cuentas reciben contraseñas aleatorias individuales.

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

Abre tres terminales en la raíz del proyecto. Activa el mismo entorno virtual en las dos primeras.

| Terminal | Comando |
| --- | --- |
| 1 · API | `python -m bank.demo serve` |
| 2 · Worker | `python -m bank.demo worker` |
| 3 · Interfaz web | `cd design/phase1/components` → `npm ci` → `npm run dev` |

Cuando los servicios estén en marcha, abre [SafeFlow](http://127.0.0.1:8790/). [Configuración de PostgreSQL, puertos, B179 y verificación (en inglés)](../../docs/setup.md)

<a id="results"></a>

## Resultados del experimento

Los nuevos entornos de simulación financiera usan reglas por defecto. Opcionalmente puedes activar B179, un modelo XGBoost con 179 variables derivadas del historial anterior al intento de pago. En el experimento sintético registrado, B179 respetó los límites de comprobaciones innecesarias en los 18 grupos obligatorios. Ningún grupo cumplió todos los criterios de detección. Seis grupos repetían exactamente la condición de referencia. No se ha medido el rendimiento en un banco real. [Datos del experimento (JSON)](../../docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json)

## Guía del repositorio

- [Operaciones bancarias y API](../../bank/)
- [Generador, variables y métricas](../../safeflow/)
- [Interfaces del cliente, de análisis y del laboratorio](../../design/phase1/components/src/workspace/)
- [Pruebas](../../tests/)

- [Arquitectura y mapa del código (en ruso)](../../docs/architecture.md)
- [Métodos y resultados (en ruso)](../../docs/phase4/README.md)
- [Informar de una vulnerabilidad](../../SECURITY.md)

© mendozie · [Licencia del código (Apache 2.0)](../../LICENSE) · [Créditos de terceros](../../THIRD_PARTY_NOTICES.md)
