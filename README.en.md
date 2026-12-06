# Telethon-FastUpload

Upload local videos over multiple Telethon connections, measure confirmed-part throughput, and send the files to a configured Telegram chat.

[简体中文](README.md) · **English**

This is a standalone upload benchmark example. It reads files in **512 KiB** chunks, uploads their parts concurrently through a locally maintained uploader, and then uses Telethon to send a message. Files are processed sequentially; concurrency applies to the parts of one file. Actual speed depends on the network, Telegram limits, and connection count. The repository makes no bandwidth or performance guarantees.

## Quick start

The commands below use PowerShell. Run them from the cloned repository root, using your chosen Python environment.

### 1. Install dependencies

```powershell
python -m pip install -r ./requirements.txt
```

[requirements.txt](requirements.txt) pins `telethon==1.42.0` and installs `python-dotenv>=1.0.1`. The uploader is included in this repository; a separate FastTelethonhelper installation is unnecessary.

### 2. Configure the client

For a first-time setup, copy the [configuration example](.env.example) and edit `.env`. If you already have a configuration, edit that file directly.

```powershell
Copy-Item ./.env.example ./.env
```

Use API credentials obtained from [Telegram's API development tools](https://my.telegram.org/apps) and a target where the signed-in account can access the chat and send files. Replace every placeholder below:

```dotenv
TELEGRAM_API_ID=your_numeric_api_id
TELEGRAM_API_HASH=your_api_hash
TELEGRAM_TARGET=@your_target_username
```

The target can also be a numeric chat ID, such as a channel or group ID in the `-100...` form. The script reuses a session; when login is required, Telethon may prompt for a phone number, verification code, and two-step verification credentials. `.env`, session files, and `downloads/` are covered by [.gitignore](.gitignore). Keep credentials and login sessions private.

### 3. Add a sample video

```powershell
New-Item -ItemType Directory -Force ./downloads
```

Place a video you intend to send in `downloads/`. The scanner recognizes `.mp4`, `.mkv`, `.mov`, `.webm`, `.avi`, `.flv`, `.m4v`, and `.ts`, case-insensitively. Results are sorted by full path, ignoring case; subdirectories are excluded by default. The uploader rejects empty files.

### 4. Start uploading

**The following command connects to Telegram and actually sends the first video in the sorted list to `TELEGRAM_TARGET`. It is not a dry run.**

```powershell
python ./Telethon_FastUpload_speed.py --connections 16 --limit 1 --no-proxy
```

To inspect the options offline instead, run:

```powershell
python ./Telethon_FastUpload_speed.py --help
```

Running without arguments opens interactive mode, asking for the file limit, recursive scanning, whether to ignore proxies, and the connection count. The script's interactive prompts and runtime messages are currently in Chinese.

## Configuration and paths

The script reads `.env` from the directory containing `Telethon_FastUpload_speed.py`. Existing process environment variables take precedence and are not overwritten by `.env`.

| Setting | Purpose and default |
| --- | --- |
| `TELEGRAM_API_ID` | Required numeric API ID. |
| `TELEGRAM_API_HASH` | Required API hash paired with the API ID. |
| `TELEGRAM_TARGET` | Required resolvable username or numeric chat ID. |
| `TELEGRAM_SESSION` | When unset, uses `session.session` beside the script. The example explicitly sets `./session.session`. |
| `TELEGRAM_PHONE` | Optional phone number for logging in again. |
| `TELEGRAM_DOWNLOAD_DIR` | When unset or empty, uses `downloads/` beside the script. The example explicitly sets `./downloads`. This is the local upload input directory. |
| `TELEGRAM_PROXY` | Optional proxy URL; a nonempty value takes precedence over the `PROXY_*` settings below. |
| `PROXY_ENABLED` | `1`, `true`, `yes`, or `on` (case-insensitive) enables the separate proxy settings. Disabled by default. |
| `PROXY_HOST` / `PROXY_PORT` | Both must be present to generate a SOCKS5 URL when the separate settings are enabled. |
| `PROXY_USER` / `PROXY_PASS` | Optional authentication for the separate SOCKS5 settings. |

Explicit relative directory or session paths are interpreted against the **current working directory of the command**. Run from the repository root, or use absolute paths when starting elsewhere. `TELEGRAM_DOWNLOAD_DIR` expands `~` and resolves to an absolute path.

A proxy URL can look like `socks5://127.0.0.1:7890`. The script's parser accepts `socks5`, `socks5h`, `socks4`, `http`, and `https`, then passes the result to Telethon. Actual supported types and optional dependencies depend on Telethon. The repository's dependency list does not include additional proxy libraries. `--no-proxy` ignores all proxy settings above.

## Command-line options

| Option | Default when running with arguments | Description |
| --- | --- | --- |
| `--connections N` | Selected automatically by file size | Sets the upload connection count per file. Use a positive integer; an explicit value is not capped at 20. |
| `--limit N` | All matching files | Processes the first N sorted files. Use a positive integer. |
| `--recursive` | No recursion | Includes subdirectories of the input directory. |
| `--no-proxy` | Reads proxy settings | Disables configured proxies. |
| `-h` / `--help` | — | Shows help and exits without connecting to Telegram. |

The automatic connection count is `min(20, max(1, ceil(file_bytes / (100 × 1024 × 1024) × 20)))`: one connection per 5 MiB, rounded up, with a maximum of 20. More connections do not necessarily improve speed. Reduce the count if you encounter limits or instability.

**Interactive defaults differ:** all files, no recursion, ignore proxies, and 16 connections. Interactive input requires positive file limits and connection counts. The CLI does not apply the same validation to `--limit`: `0` processes all files, and negative values exclude trailing files through Python slicing. Use a positive value or omit the option.

## Upload flow and success criteria

```mermaid
flowchart TD
    A[Log in and resolve target and file list] --> B[Initialize connections for one file]
    B --> C[Read and schedule 512 KiB parts]
    C --> D{Every part RPC returns literal True?}
    D -->|Yes| E[Count confirmed bytes and await all parts]
    E --> F{Part counts and byte total match?}
    F -->|Yes| G[Clean up upload connections]
    G -->|Success| H[Report 100% and return a file handle]
    H --> I[Call send_file to send the message]
    I -->|Success| J[Report message sent]
    I -->|Failure| K[Report stage=send_file and exit]
    B -->|Initialization failure or cancellation| L[Cancel and await pending tasks and attempt all disconnects]
    C -->|Read failure or cancellation| L
    D -->|No or exception or cancellation| L
    F -->|No| L
    G -->|Failure or cancellation| L
    L --> M[Preserve the original exception and return no success handle]
```

**Confirmed parts, 100% progress, and a sent message are three distinct states.**

- Bytes count as confirmed only when the part RPC returns literal `True`. Reading or queuing data does not advance progress, and rounding never displays 100% before completion.
- Once all parts finish, the uploader checks queued and confirmed part counts and the byte total, then cleans up upload connections. Only afterward does it report the final 100% and return an `InputFile` or `InputFileBig` handle.
- `send_file` then sends the message using that handle. `上传确认完成` means the upload is confirmed; wait for `消息发送完成` to confirm that the send call succeeded. A failed send reports `stage=send_file`, even if progress already reached 100%.

On connection initialization failure, part upload failure, or task cancellation, the uploader cancels and awaits pending initialization/RPC tasks and attempts to disconnect every created upload connection, including connections that never finished initializing. Repeated cancellation does not skip cleanup. Disconnect errors are logged without replacing the original failure. A successful upload followed by a disconnect failure also returns no success handle. During processing after `client.start()` succeeds, the main client disconnects in a `finally` block; login/start failures are outside that block.

In progress output, `inst` is the confirmation rate between consecutive updates, and `avg` is the average over the progress callback's lifetime. Per-file elapsed time and the final aggregate measure the upload call, including initialization, part confirmation, and cleanup, **excluding the subsequent message send**. The final aggregate is printed only after every file has been sent successfully. Although labels say `MB` / `MB/s`, the calculation divides by `1024 × 1024`, so the units are MiB / MiB/s.

## Repository layout

- [Telethon_FastUpload_speed.py](Telethon_FastUpload_speed.py): configuration, scanning, interactive/CLI entry point, timing, and message sending.
- [fast_upload.py](fast_upload.py): locally maintained parallel uploader, confirmation checks, and connection cleanup.
- [.env.example](.env.example): configuration example.
- [requirements.txt](requirements.txt): runtime dependencies.
- [tests/test_upload.py](tests/test_upload.py): offline regression tests with mocked network boundaries.
- [LICENSES/FastTelethonhelper-MIT.txt](LICENSES/FastTelethonhelper-MIT.txt): upstream MIT license and copyright notices for the uploader.
- [README.md](README.md) / [README.en.md](README.en.md): Chinese and English documentation.

`.env`, session files, and `downloads/` are local configuration or runtime data, not shipped repository files. The entry point has a single `.py` suffix: `Telethon_FastUpload_speed.py`.

## Troubleshooting

| Symptom or stage | What to check |
| --- | --- |
| Missing API ID, API hash, or target | Check `.env` beside the script, replace placeholders, and inspect process environment overrides. The API ID must be numeric. |
| `downloads 目录不存在` or no videos found | Check the input path, extensions, and recursion setting. With no matching files, the script prints a message and returns 0. It starts the client and resolves the target before scanning, so this is not an offline check. |
| Login or target resolution fails | Check API credentials, session, login prompts, and the account's access to the target. |
| `stage=initialize` | Inspect the original exception and connection count. Check network and proxy settings; consider retrying with fewer connections. |
| `stage=read` / `stage=read/upload` | Check for an empty, unreadable, or changing file. Also inspect any inner `stage=upload` exception identifying the failed part. |
| `stage=upload` / `stage=finish` | Inspect `part`, `connections`, and the original exception. Non-`True` RPC results and mismatched confirmation counts are failures; no success handle is generated. |
| `stage=disconnect` | Connection cleanup failed. If an earlier upload failure also occurred, the original exception is still propagated. |
| `stage=send_file` after 100% | The upload was confirmed, but sending the message failed. Use the original error to investigate target permissions, Telegram limits, and network conditions. |

An exception stops the batch; the script does not continue with later files. There is no batch-level automatic retry or resumable upload. Running it again starts from the scanned file list and may resend files that were already sent successfully.

## Offline validation

After installing dependencies, run from the repository root:

```powershell
python ./Telethon_FastUpload_speed.py --help
python -m unittest discover -s tests -v
```

These help and test commands need no Telegram credentials and do not connect to Telegram or send messages. The tests replace network boundaries and cover part confirmation, small/large file handles, progress, file read failures, initialization failures, cancellation and repeated cancellation, disconnect failures, and message send failures. Passing offline tests does not validate live network throughput or account permissions.

## Upstream attribution and licensing

Connection setup and upload scheduling in [fast_upload.py](fast_upload.py) are adapted from [FastTelethonhelper 1.0.7](https://github.com/MiyukiKun/FastTelethonhelper/tree/49e9c5005ff48d07b639fc62a5da5d4688cabf00), upstream commit `49e9c5005ff48d07b639fc62a5da5d4688cabf00`. Confirmation, progress, and cleanup behavior are maintained locally.

The upstream notices credit MiyukiKun (2021) and Tulir Asokan (2019). The underlying implementation derives from `parallel_file_transfer.py` in [mautrix-telegram](https://github.com/tulir/mautrix-telegram), with permission to distribute it under MIT. See the [full upstream license](LICENSES/FastTelethonhelper-MIT.txt). This attribution applies to the incorporated upstream code; the repository currently provides no separate license file covering the entire project.
