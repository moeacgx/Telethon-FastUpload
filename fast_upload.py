"""本仓库维护的 FastTelethon 并行上传实现。

上传调度与连接建立改编自 FastTelethonhelper 1.0.7：
https://github.com/MiyukiKun/FastTelethonhelper/tree/49e9c5005ff48d07b639fc62a5da5d4688cabf00
Copyright (c) 2021 MiyukiKun
Based on parallel_file_transfer.py from mautrix-telegram, with permission
to distribute under the MIT license.
Copyright (C) 2019 Tulir Asokan - https://github.com/tulir/mautrix-telegram
完整许可见 LICENSES/FastTelethonhelper-MIT.txt。
"""

import asyncio
import copy
import hashlib
import inspect
import logging
import math
from pathlib import Path
from typing import Optional

from telethon import TelegramClient, helpers
from telethon.network import MTProtoSender
from telethon.tl.alltlobjects import LAYER
from telethon.tl.functions import InvokeWithLayerRequest
from telethon.tl.functions.auth import (
    ExportAuthorizationRequest,
    ImportAuthorizationRequest,
)
from telethon.tl.functions.upload import SaveBigFilePartRequest, SaveFilePartRequest
from telethon.tl.types import InputFile, InputFileBig

log = logging.getLogger(__name__)


def _record_error(error: BaseException, context: str) -> None:
    # 附加上下文而不包装异常，保留 RPC 异常类型、对象与原始 traceback。
    if hasattr(error, "add_note"):
        error.add_note(context)
    log.error("%s exception=%s: %s", context, type(error).__name__, error)


class UploadPartError(RuntimeError):
    """服务器没有明确确认分块，不能生成成功句柄。"""


class UploadSender:
    def __init__(self, owner, sender, file_id, part_count, big, index, stride):
        self.owner = owner
        self.sender = sender
        if big:
            self.request = SaveBigFilePartRequest(file_id, index, part_count, b"")
        else:
            self.request = SaveFilePartRequest(file_id, index, b"")
        self.stride = stride
        self.previous = None

    async def next(self, data: bytes) -> None:
        # 同一连接最多一块在途，复用请求前必须观察上一块的结果。
        if self.previous is not None:
            await self.previous
        self.previous = asyncio.create_task(self._next(data))

    async def _next(self, data: bytes) -> None:
        part = self.request.file_part
        self.request.bytes = data
        try:
            result = await self.owner.client._call(self.sender, self.request)
            if result is not True:
                raise UploadPartError(
                    f"stage=upload part={part} connections={self.stride} RPC={result!r}，预期 True"
                )
            await self.owner.confirm(len(data))
            self.request.file_part += self.stride
        except BaseException as error:
            _record_error(error, f"stage=upload part={part} connections={self.stride}")
            raise


class ParallelTransferrer:
    def __init__(self, client: TelegramClient, file_size: int, progress_callback=None):
        self.client = client
        self.dc_id = client.session.dc_id
        self.auth_key = client.session.auth_key
        self.file_size = file_size
        self.progress_callback = progress_callback
        self.senders = []
        self._raw_senders = []
        self._init_tasks = []
        self._close_task = None
        self._progress_lock = asyncio.Lock()
        self.connections = 0
        self.part_count = 0
        self.upload_ticker = 0
        self.queued_parts = 0
        self.confirmed_parts = 0
        self.confirmed_bytes = 0

    @staticmethod
    def _get_connection_count(file_size: int) -> int:
        return min(20, max(1, math.ceil(file_size / (100 * 1024 * 1024) * 20)))

    async def _create_sender(self):
        dc = await self.client._get_dc(self.dc_id)
        sender = MTProtoSender(self.auth_key, loggers=self.client._log)
        # 构造后立即登记，connect / 授权尚未成功也归本次上传负责清理。
        self._raw_senders.append(sender)
        await sender.connect(
            self.client._connection(
                dc.ip_address,
                dc.port,
                dc.id,
                loggers=self.client._log,
                proxy=self.client._proxy,
            )
        )
        if not self.auth_key:
            auth = await self.client(ExportAuthorizationRequest(self.dc_id))
            init_request = copy.copy(self.client._init_request)
            init_request.query = ImportAuthorizationRequest(
                id=auth.id, bytes=auth.bytes
            )
            await sender.send(InvokeWithLayerRequest(LAYER, init_request))
            self.auth_key = sender.auth_key
        return sender

    async def _create_upload_sender(self, file_id, big, index):
        try:
            sender = await self._create_sender()
            upload_sender = UploadSender(
                self, sender, file_id, self.part_count, big, index, self.connections
            )
            self.senders.append(upload_sender)
            return upload_sender
        except BaseException as error:
            _record_error(
                error, f"stage=initialize part={index} connections={self.connections}"
            )
            raise

    async def _init_upload(self, connections, file_id, part_count, big):
        self.connections = connections
        self.part_count = part_count
        # 延续上游：首连接完成授权后，再并行初始化其余连接。
        first = await self._create_upload_sender(file_id, big, 0)
        self._init_tasks = [
            asyncio.create_task(self._create_upload_sender(file_id, big, index))
            for index in range(1, connections)
        ]
        others = await asyncio.gather(*self._init_tasks)
        self.senders = [first, *others]

    async def confirm(self, size: int):
        # 回调可能是协程；串行报告保证累计确认进度不会倒退。
        async with self._progress_lock:
            self.confirmed_parts += 1
            self.confirmed_bytes += size
            if self.confirmed_bytes < self.file_size:
                await self.report_progress(self.confirmed_bytes)

    async def report_progress(self, current: int):
        if self.progress_callback:
            result = self.progress_callback(current, self.file_size)
            if inspect.isawaitable(result):
                await result

    async def upload(self, data: bytes):
        if self.queued_parts >= self.part_count:
            raise UploadPartError(
                f"stage=read part={self.queued_parts} connections={self.connections} 文件多于预期分块"
            )
        await self.senders[self.upload_ticker].next(data)
        self.upload_ticker = (self.upload_ticker + 1) % len(self.senders)
        self.queued_parts += 1

    async def finish_upload(self):
        await asyncio.gather(
            *[sender.previous for sender in self.senders if sender.previous is not None]
        )
        if (
            self.queued_parts != self.part_count
            or self.confirmed_parts != self.part_count
            or self.confirmed_bytes != self.file_size
        ):
            raise UploadPartError(
                f"stage=finish part={self.confirmed_parts}/{self.part_count} "
                f"connections={self.connections} queued={self.queued_parts} "
                f"confirmed_bytes={self.confirmed_bytes}/{self.file_size} 确认数与预期不符"
            )

    async def _cleanup(self):
        pending = [*self._init_tasks]
        pending.extend(
            sender.previous for sender in self.senders if sender.previous is not None
        )
        for task in pending:
            if not task.done():
                task.cancel()
        # 先收敛初始化任务，确保其登记的 sender 全部进入下一步清理。
        await asyncio.gather(*pending, return_exceptions=True)
        results = await asyncio.gather(
            *[sender.disconnect() for sender in self._raw_senders],
            return_exceptions=True,
        )
        errors = []
        for index, result in enumerate(results):
            if isinstance(result, BaseException):
                _record_error(
                    result,
                    f"stage=disconnect sender={index} connections={self.connections}",
                )
                errors.append(result)
        return errors

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._cleanup())
        interrupted = None
        # 清理有自己的任务；再次取消上传也不能留下未结束的初始化/RPC/断连任务。
        while not self._close_task.done():
            try:
                await asyncio.shield(self._close_task)
            except asyncio.CancelledError as error:
                if interrupted is None:
                    interrupted = error
        errors = self._close_task.result()
        if interrupted is not None:
            raise interrupted
        if errors:
            raise errors[0]


async def upload_file(
    *,
    client: TelegramClient,
    file_path: Path,
    progress_callback=None,
    connections: Optional[int] = None,
    part_size: int = 512 * 1024,
):
    file_size = file_path.stat().st_size
    if file_size <= 0:
        raise ValueError("stage=read 文件不能为空")
    if not isinstance(part_size, int) or part_size <= 0 or (512 * 1024) % part_size:
        raise ValueError("stage=read part_size 必须是 512 KiB 的正整数约数")
    if part_size % 1024:
        raise ValueError("stage=read part_size 必须是 1024 的倍数")
    if connections is not None and (
        not isinstance(connections, int) or connections < 1
    ):
        raise ValueError("stage=initialize connections 必须是正整数")
    file_id = helpers.generate_random_long()
    part_count = (file_size + part_size - 1) // part_size
    is_large = file_size > 10 * 1024 * 1024
    uploader = ParallelTransferrer(client, file_size, progress_callback)
    connections = connections or uploader._get_connection_count(file_size)
    md5 = hashlib.md5()
    stage = "initialize"
    try:
        await uploader._init_upload(connections, file_id, part_count, is_large)
        stage = "read/upload"
        with file_path.open("rb") as stream:
            while chunk := stream.read(part_size):
                await uploader.upload(chunk)
                if not is_large:
                    md5.update(chunk)
        stage = "finish"
        await uploader.finish_upload()
        stage = "disconnect"
        await uploader.close()
    except BaseException as error:
        _record_error(
            error,
            f"stage={stage} file={file_path.name} part={uploader.confirmed_parts}/{part_count} "
            f"connections={connections}",
        )
        try:
            await uploader.close()
        except BaseException:
            # 断连失败已逐一记录，不得覆盖最初的 RPC、初始化或取消异常。
            pass
        raise
    # 只有全部确认、计数校验和连接清理均完成，才报告最终 100% 并返回句柄。
    await uploader.report_progress(file_size)
    if is_large:
        return InputFileBig(file_id, part_count, file_path.name)
    return InputFile(file_id, part_count, file_path.name, md5.hexdigest())
