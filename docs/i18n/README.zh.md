<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../../docs/media/safeflow-mark-dark.svg">
    <img src="../../docs/media/safeflow-mark.svg" width="72" height="72" alt="SafeFlow">
  </picture>
</p>

<h1 align="center">SafeFlow</h1>
<p align="center"><strong>模拟手机银行与反欺诈实验室</strong></p>
<p align="center"><a href="../../README.md">Русский</a> · <a href="README.en.md">English</a> · <b>简体中文</b> · <a href="README.es.md">Español</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a></p>
<p align="center">
  <a href="https://github.com/mendozie/SafeFlow-Public/releases"><kbd>下载 Windows 版</kbd></a> &nbsp;
  <a href="#start"><kbd>本地运行</kbd></a> &nbsp;
  <a href="https://mendozie.github.io/SafeFlow-Public/"><kbd>体验演示</kbd></a> &nbsp;
  <a href="#results"><kbd>实验结果</kbd></a>
</p>

先在模拟银行发起转账，查看资金是到账还是被冻结，再从分析员的视角核对同一笔交易。实验室支持重放合成交易流，查看检测器标记了哪些付款。

![客户界面中的余额、收款人和转账记录](../../docs/media/client.png)

<a id="demo"></a>

## 跟踪一笔转账

打开[浏览器演示](https://mendozie.github.io/SafeFlow-Public/)，在 «Переводы»（转账）中选择收款人并发起一笔测试转账。通过回执可以进入分析员工作区，查看同一笔交易以及系统作出判断的原因。你还可以查看信用卡账单，或在实验室中比较不同的检测器。演示无需注册，刷新页面后会恢复初始状态。

要在本地安装的 SafeFlow 中完成以下步骤，请使用 `demo` 账户登录。界面语言为俄语。

1. 打开 «Мой банк»（客户），选择收款人并发起一笔小额转账。付款完成后可以查看回执。如果需要确认，相应金额会暂时冻结。
2. 打开 «Аналитик»（分析），按姓名搜索收款人，再根据金额打开刚才的转账。在交易详情中查看付款状态、评估时已知的信息和操作记录。
3. 打开 «Лаборатория»（实验室），选择场景并运行一小批交易。比较已保存的运行结果，也可以查看单个事件。

![分析员工作区的交易队列](../../docs/media/analysis.png)

<a id="start"></a>

## 本地运行

**Windows 11 x64。** 下载 [SafeFlow-Setup-x64.exe](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe)，用当前 Windows 账户运行。安装包自带 Python、PostgreSQL 和银行界面。从开始菜单打开 SafeFlow，首次启动时为 `demo` 账户设置密码。SafeFlow 会自动配置数据库，并在浏览器中打开模拟银行。测试版 `v0.1.0-beta.2` 未加数字签名。[版本说明](https://github.com/mendozie/SafeFlow-Public/releases/tag/v0.1.0-beta.2) · [SHA-256 校验值](https://github.com/mendozie/SafeFlow-Public/releases/download/v0.1.0-beta.2/SafeFlow-Setup-x64.exe.sha256)

点击 «Остановить стенд» 可停止运行，历史记录保存在 `%LOCALAPPDATA%\SafeFlow` 中。更新前请先关闭 SafeFlow 窗口。如需试用 B179，请在启动窗口中勾选对应选项，重启后创建一个新的金融沙盒。

**从源代码运行**

需要 Python 3.14.10、Node.js 26.8.2、npm 和 PostgreSQL 18。在 Windows 上运行 `py -3.14 --version` 检查 Python 版本，在 Linux 或 macOS 上运行 `python3.14 --version`。

```sh
git clone https://github.com/mendozie/SafeFlow-Public.git
cd SafeFlow-Public
```

启动 PostgreSQL，并在同一个终端中检查以下工具。如果 PowerShell 阻止运行 `npm.ps1`，请使用 `npm.cmd`。

```sh
node --version
npm --version
psql --version
createuser --version
createdb --version
pg_isready -h 127.0.0.1
```

当 `pg_isready` 显示 `accepting connections` 后，以 PostgreSQL 管理员身份创建专用角色和空数据库。如果端口不是默认的 `5432`，请在当前终端和两个后端终端中设置 `PGPORT`。`createuser` 会提示你为新角色设置密码。

如果已为本项目创建角色和数据库，可跳过下面两条创建命令，直接检查连接。

```sh
createuser -h 127.0.0.1 -U postgres --pwprompt safeflow
createdb -h 127.0.0.1 -U postgres --owner=safeflow safeflow_demo
```

将主机 `127.0.0.1`、实际端口、数据库 `safeflow_demo`、角色 `safeflow` 及其密码写入 [PostgreSQL 密码文件](https://www.postgresql.org/docs/18/libpq-pgpass.html)。运行以下命令，检查能否在无需手动输入密码的情况下连接数据库。

```sh
psql -X -w -h 127.0.0.1 -U safeflow -d safeflow_demo -c "SELECT current_database(), current_user, current_setting('server_version') AS server_version"
```

结果应显示 `safeflow_demo`、`safeflow` 以及服务器版本 `18.x`。然后在仓库根目录创建并激活虚拟环境。

**Windows (PowerShell)**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

如果 PowerShell 阻止激活虚拟环境，请在两个后端终端中使用 `.\.venv\Scripts\python.exe` 代替 `python`。

**Linux / macOS**

```sh
python3.14 -m venv .venv
. .venv/bin/activate
```

安装依赖。初始化时，为 `demo` 设置至少 10 个字符的密码。系统会为其他账户分别生成随机密码。

```sh
python -m pip install -r requirements.txt
python -m bank.demo init
```

在仓库根目录打开三个终端，在前两个终端中激活同一个 Python 虚拟环境。

| 终端 | 命令 |
| --- | --- |
| 1 · API | `python -m bank.demo serve` |
| 2 · Worker | `python -m bank.demo worker` |
| 3 · 网页界面 | `cd design/phase1/components` → `npm ci` → `npm run dev` |

服务启动后即可打开 [SafeFlow](http://127.0.0.1:8790/)。[数据库配置、端口、B179 与安装验证（英文）](../../docs/setup.md)

<a id="results"></a>

## 实验结果

新建的金融沙箱默认使用规则检测，也可启用 B179。这个 XGBoost 模型使用付款尝试之前的事件历史构造 179 个特征。在已记录的合成实验中，B179 在全部 18 个必测组内均满足额外检查次数等限制，但没有一组满足全部检测标准。其中六组完全重复了基线条件。该实验没有测量模型在真实银行中的效果。 [实验数据 (JSON)](../../docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json)

## 代码导航

- [银行业务与 API](../../bank/)
- [生成器、特征与指标](../../safeflow/)
- [客户、分析员和实验室界面](../../design/phase1/components/src/workspace/)
- [测试](../../tests/)

- [架构与代码地图（俄语）](../../docs/architecture.md)
- [实验方法与结果（俄语）](../../docs/phase4/README.md)
- [报告安全问题](../../SECURITY.md)

© mendozie · [代码许可证 (Apache 2.0)](../../LICENSE) · [第三方声明](../../THIRD_PARTY_NOTICES.md)
