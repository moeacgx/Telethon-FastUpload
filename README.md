# Telethon-FastUpload

用 Telethon 多连接上传本地视频，测量已确认分片的传输速率，并将文件发送到指定 Telegram 会话。

**简体中文** · [English](README.en.md)

本项目是一个独立的上传测速示例：按 **512 KiB** 读取文件，通过本地维护的上传器并发发送分片，再调用 Telethon 发送消息。文件依次处理，并行发生在单个文件的分片上传阶段。实际速度取决于网络、Telegram 限制和连接数；仓库不提供带宽或性能保证。

## 快速上手

以下命令以 PowerShell 为例，在克隆后的仓库根目录执行，使用你选定的 Python 环境。

### 1. 安装依赖

```powershell
python -m pip install -r ./requirements.txt
```

[requirements.txt](requirements.txt) 固定 `telethon==1.42.0`，并安装 `python-dotenv>=1.0.1`。上传器随仓库提供，无需另装 FastTelethonhelper。

### 2. 填写配置

首次使用时复制 [配置样例](.env.example)，然后编辑 `.env`；已有配置时直接编辑原文件。

```powershell
Copy-Item ./.env.example ./.env
```

填入你在 [Telegram API 开发工具](https://my.telegram.org/apps) 获取的 API 信息，以及当前账号能够访问并发送文件的目标。下列值都是占位符，需要替换：

```dotenv
TELEGRAM_API_ID=your_numeric_api_id
TELEGRAM_API_HASH=your_api_hash
TELEGRAM_TARGET=@your_target_username
```

目标也可以使用数字会话 ID，例如 `-100...` 形式的频道或群 ID。脚本会复用 session；需要登录时，Telethon 可能提示输入手机号、验证码及两步验证密码。`.env`、session 文件和 `downloads/` 已被 [.gitignore](.gitignore) 忽略，请保管好凭据和登录会话。

### 3. 准备一个视频样本

```powershell
New-Item -ItemType Directory -Force ./downloads
```

将一个你准备发送的视频放入 `downloads/`。支持扫描的扩展名为 `.mp4`、`.mkv`、`.mov`、`.webm`、`.avi`、`.flv`、`.m4v`、`.ts`，不区分大小写。扫描结果按完整路径忽略大小写排序，默认不含子目录；空文件会被上传器拒绝。

### 4. 开始上传

**下面的命令会连接 Telegram，并将排序后的第一个视频实际发送到 `TELEGRAM_TARGET`，不是演练模式。**

```powershell
python ./Telethon_FastUpload_speed.py --connections 16 --limit 1 --no-proxy
```

若只想离线查看参数，使用：

```powershell
python ./Telethon_FastUpload_speed.py --help
```

不带参数运行会进入交互模式，依次询问文件数量、是否递归、是否忽略代理和连接数。脚本当前的交互提示与运行日志为中文。

## 配置与路径

脚本从 `Telethon_FastUpload_speed.py` 所在目录读取 `.env`；已有的进程环境变量优先，不会被 `.env` 覆盖。

| 配置项 | 用途与默认值 |
| --- | --- |
| `TELEGRAM_API_ID` | 必填，数字 API ID。 |
| `TELEGRAM_API_HASH` | 必填，与 API ID 配套的 API hash。 |
| `TELEGRAM_TARGET` | 必填，可解析的 username 或数字会话 ID。 |
| `TELEGRAM_SESSION` | 未设置时使用脚本目录下的 `session.session`；样例填写的是 `./session.session`。 |
| `TELEGRAM_PHONE` | 可选，需要重新登录时使用的手机号。 |
| `TELEGRAM_DOWNLOAD_DIR` | 未设置或为空时使用脚本目录下的 `downloads/`；样例填写的是 `./downloads`。该目录是本地上传输入目录。 |
| `TELEGRAM_PROXY` | 可选，代理 URL；非空时优先于下列 `PROXY_*` 配置。 |
| `PROXY_ENABLED` | `1`、`true`、`yes`、`on`（不区分大小写）启用分项代理配置，默认不启用。 |
| `PROXY_HOST` / `PROXY_PORT` | 分项配置启用时，两者都必须有值才会生成 SOCKS5 URL。 |
| `PROXY_USER` / `PROXY_PASS` | 分项 SOCKS5 配置的可选认证信息。 |

显式填写的相对目录或 session 路径按**启动命令的当前工作目录**解释。因此建议在仓库根目录运行；从其他目录启动时可填写绝对路径。`TELEGRAM_DOWNLOAD_DIR` 会展开 `~` 并解析为绝对路径。

代理 URL 可写成 `socks5://127.0.0.1:7890`。脚本解析器接受 `socks5`、`socks5h`、`socks4`、`http`、`https`，随后交给 Telethon 处理；实际可用类型及可选依赖以 Telethon 为准。仓库依赖清单没有包含额外代理库。使用 `--no-proxy` 会忽略上述全部代理配置。

## 命令行参数

| 参数 | 带参数运行时的默认行为 | 说明 |
| --- | --- | --- |
| `--connections N` | 按文件大小自动选择 | 指定单文件上传连接数，使用正整数；手动值没有 20 的上限。 |
| `--limit N` | 上传全部匹配文件 | 只处理排序后的前 N 个文件，建议使用正整数。 |
| `--recursive` | 不递归 | 同时扫描输入目录的子目录。 |
| `--no-proxy` | 读取代理配置 | 强制不使用已配置的代理。 |
| `-h` / `--help` | — | 显示帮助并退出，不连接 Telegram。 |

自动连接数为 `min(20, max(1, ceil(文件字节数 / (100 × 1024 × 1024) × 20)))`，即每 5 MiB 向上取整增加一个连接，上限 20。更多连接不一定更快，遇到限制或不稳定时可降低连接数。

**交互模式默认值不同：** 全部文件、不递归、忽略代理、16 个连接。交互输入要求数量和连接数为正整数；命令行 `--limit` 没有同样的校验，`0` 会处理全部文件，负数会按 Python 切片排除末尾文件，请使用正数或省略该选项。

## 上传流程与成功判据

```mermaid
flowchart TD
    A[登录并解析目标与文件列表] --> B[初始化单文件上传连接]
    B --> C[按 512 KiB 读取并调度分片]
    C --> D{每片 RPC 明确返回 True?}
    D -->|是| E[累计已确认字节并等待全部分片]
    E --> F{分片数量与字节总数一致?}
    F -->|是| G[清理上传连接]
    G -->|成功| H[显示 100% 并返回文件句柄]
    H --> I[调用 send_file 发送消息]
    I -->|成功| J[报告消息发送完成]
    I -->|失败| K[报告 stage=send_file 并退出]
    B -->|初始化失败或取消| L[取消并等待在途任务 尝试断开全部已创建连接]
    C -->|读取失败或取消| L
    D -->|否或异常或取消| L
    F -->|否| L
    G -->|失败或取消| L
    L --> M[保留原始异常 不返回成功句柄]
```

**已确认分片、显示 100%、消息发送完成是三个不同的状态。**

- 只有分片 RPC 明确返回 `True`，才累计确认字节。读取或排队的数据不计入进度，尚未完成时也不会因四舍五入显示 100%。
- 全部分片返回后，上传器核对已排队分片数、已确认分片数和总字节数，并完成上传连接清理；之后才报告最终 100% 并返回 `InputFile` 或 `InputFileBig`。
- `send_file` 随后使用文件句柄发送消息。日志中的 `上传确认完成` 不代表消息已经发出；应继续确认 `消息发送完成`。发送失败会报告 `stage=send_file`，即使此前进度已经到 100%。

连接初始化失败、分片上传失败或任务取消时，上传器会取消并等待在途初始化/RPC 任务，并尝试断开所有已创建的上传连接，包括尚未初始化成功的连接。再次取消不会跳过清理；断连异常会记录，且不会覆盖最初的失败。若上传本身成功但断连失败，也不会返回成功句柄。主客户端在 `client.start()` 成功后的处理阶段通过 `finally` 断开；登录启动失败不在这个 `finally` 范围内。

进度中的 `inst` 为相邻两次输出间的确认速率，`avg` 为该进度回调生命周期内的平均速率。单文件用时及最终总计统计上传调用（含初始化、分片确认和清理），**不含后续消息发送耗时**；最终总计只在所有文件发送成功后输出。日志虽然标为 `MB` / `MB/s`，实际按 `1024 × 1024` 换算，即 MiB / MiB/s。

## 仓库结构

- [Telethon_FastUpload_speed.py](Telethon_FastUpload_speed.py)：配置、文件扫描、交互与 CLI、测速和消息发送入口。
- [fast_upload.py](fast_upload.py)：本地维护的并行分片上传器、确认校验和连接清理。
- [.env.example](.env.example)：配置样例。
- [requirements.txt](requirements.txt)：运行依赖。
- [tests/test_upload.py](tests/test_upload.py)：使用模拟网络边界的离线回归测试。
- [LICENSES/FastTelethonhelper-MIT.txt](LICENSES/FastTelethonhelper-MIT.txt)：上传器上游 MIT 许可与版权声明。
- [README.md](README.md) / [README.en.md](README.en.md)：中文与英文使用说明。

`.env`、session 和 `downloads/` 是本地配置或运行数据，不随仓库提供。入口文件名只有一个 `.py` 后缀：`Telethon_FastUpload_speed.py`。

## 失败诊断

| 现象或阶段 | 排查方向 |
| --- | --- |
| 缺少 API ID、API hash 或目标 | 检查脚本目录中的 `.env`、占位符是否替换，以及进程环境变量是否覆盖配置。API ID 必须是数字。 |
| `downloads 目录不存在` 或未找到视频 | 核对输入路径、扩展名、递归选项。没有匹配文件时会打印提示并返回 0；扫描前已启动客户端并解析目标，因此这不属于离线检查。 |
| 登录失败或无法解析目标 | 检查 API 凭据、session、登录提示和当前账号的目标访问权限。 |
| `stage=initialize` | 查看原始异常及连接数，检查网络与代理配置，可降低连接数后重试。 |
| `stage=read` / `stage=read/upload` | 检查文件是否为空、是否可读、上传期间是否变化；也查看内层 `stage=upload` 的具体分片异常。 |
| `stage=upload` / `stage=finish` | 查看 `part`、`connections` 和原始异常。非 `True` 的 RPC 结果或确认数量不匹配都视为失败，不会生成成功句柄。 |
| `stage=disconnect` | 连接清理发生异常。若同时有更早的上传异常，最初的异常仍会向外抛出。 |
| 100% 后出现 `stage=send_file` | 上传已确认，但消息发送失败；根据原始错误检查目标发送权限、Telegram 限制及网络情况。 |

脚本遇到异常会停止当前批次，不会继续处理后续文件。没有批次级自动重试或断点续传；重新运行会从扫描结果重新开始，也可能再次发送先前已成功发送的文件。

## 离线验证

安装依赖后，在仓库根目录运行：

```powershell
python ./Telethon_FastUpload_speed.py --help
python -m unittest discover -s tests -v
```

上述帮助和测试不需要填写 Telegram 凭据，也不会连接 Telegram 或发送消息。测试替换网络边界，覆盖分片确认、大小文件句柄、进度、读文件失败、初始化失败、取消及重复取消、断连失败和消息发送失败等行为。离线通过不代表真实网络吞吐或账号权限已验证。

## 上游与许可归属

[fast_upload.py](fast_upload.py) 的连接建立与上传调度改编自 [FastTelethonhelper 1.0.7](https://github.com/MiyukiKun/FastTelethonhelper/tree/49e9c5005ff48d07b639fc62a5da5d4688cabf00)，对应上游提交 `49e9c5005ff48d07b639fc62a5da5d4688cabf00`，并在本仓库维护确认、进度和清理逻辑。

上游声明包含 MiyukiKun（2021）及 Tulir Asokan（2019）的版权；其基础实现来自 [mautrix-telegram](https://github.com/tulir/mautrix-telegram) 的 `parallel_file_transfer.py`，获准按 MIT 分发。完整文本见 [上游许可文件](LICENSES/FastTelethonhelper-MIT.txt)。这是所纳入上游代码的许可归属；当前仓库未提供覆盖整个项目的独立许可证文件。
