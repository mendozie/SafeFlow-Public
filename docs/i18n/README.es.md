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
  <a href="#demo"><kbd>Probar la demo</kbd></a> &nbsp;
  <a href="#results"><kbd>Resultados</kbd></a>
</p>

Envía una transferencia de prueba, sigue el dinero y abre la misma operación en el panel de análisis. El laboratorio permite reproducir un flujo de pagos sintéticos y ver cuáles marca el detector.

![Panel del cliente con el saldo, los destinatarios y el historial de transferencias](../../docs/media/client.png)

<a id="demo"></a>

## Sigue una transferencia

Inicia sesión con la cuenta `demo`. La interfaz de la aplicación está en ruso.

1. Abre «Мой банк» (Cliente), elige un destinatario y envía un importe pequeño. Cuando el pago se liquide, podrás ver el comprobante. Si requiere confirmación, el dinero quedará retenido.
2. En «Аналитик» (Análisis), busca al destinatario por su nombre y abre la transferencia del importe correspondiente. Abre el detalle para ver su estado, la información disponible al evaluarla y el historial de acciones.
3. En «Лаборатория» (Laboratorio), elige un escenario y ejecuta una serie corta. Compara los resultados guardados y examina un evento concreto.

![Cola de operaciones en el panel de análisis](../../docs/media/analysis.png)

<a id="start"></a>

## Ejecución en local

**Windows 11 x64.** Descarga `SafeFlow-Setup-x64.exe` desde GitHub Releases, instálalo para tu cuenta de Windows y abre SafeFlow desde el menú Inicio. La primera vez, elige una contraseña para `demo`. SafeFlow prepara su propia base de datos PostgreSQL y abre el banco en el navegador. La instalación y el laboratorio funcionan sin conexión. La primera beta se distribuye sin firma digital. [Descargas para Windows y sumas SHA-256](https://github.com/mendozie/SafeFlow-Public/releases)

**Ejecución desde el código fuente**

Necesitas Python 3.14, Node.js 26.8.2 con npm y PostgreSQL 18. Inicia PostgreSQL en tu equipo. Con la cuenta de administración de PostgreSQL, crea un rol dedicado y una base de datos vacía. `createuser` te pedirá la contraseña del rol.

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

Guarda la contraseña en el archivo de contraseñas de PostgreSQL para `127.0.0.1:5432`, la base `safeflow_demo` y el usuario `safeflow`. Crea y activa un entorno virtual desde la raíz del repositorio. [Formato del archivo de contraseñas](https://www.postgresql.org/docs/18/libpq-pgpass.html)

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

Instala los paquetes. Durante la inicialización, elige una contraseña distinta de al menos 10 caracteres para las cuentas de prueba.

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

Cuando los servicios estén en marcha, abre [SafeFlow](http://127.0.0.1:8790/). [Configuración de PostgreSQL, puertos, B179 y verificación](../../docs/setup.md)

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
