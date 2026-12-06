import asyncio
import argparse
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import fast_upload as transport
from telethon.tl.types import InputFile, InputFileBig

import Telethon_FastUpload_speed as speed


class OfflineClient:
    """只替换网络边界，保留真实上传调度、请求与文件句柄。"""

    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.session = SimpleNamespace(dc_id=2, auth_key=object())
        self._log = {}
        self._proxy = None
        self._connection = lambda *args, **kwargs: object()
        self.senders = []
        self.requests = []
        self.results = {}
        self.connect_results = {}
        self.disconnect_error = None
        self.disconnect_gate = None
        self.gate = None
        self.connect_gate = None
        self.started = asyncio.Event()
        self.disconnected = asyncio.Event()

    async def _get_dc(self, dc_id):
        return SimpleNamespace(id=dc_id, ip_address="offline", port=443)

    async def _call(self, sender, request):
        self.requests.append((request.file_part, bytes(request.bytes), type(request)))
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        result = self.results.get(request.file_part, True)
        if isinstance(result, BaseException):
            raise result
        return result

    def make_sender(self, *args, **kwargs):
        owner = self

        class Sender:
            closed = False

            async def connect(self, connection):
                index = owner.senders.index(self)
                if owner.connect_gate is not None and index:
                    owner.started.set()
                    await owner.connect_gate.wait()
                result = owner.connect_results.get(index)
                if isinstance(result, BaseException):
                    raise result

            async def disconnect(self):
                owner.disconnected.set()
                if owner.disconnect_gate is not None:
                    await owner.disconnect_gate.wait()
                self.closed = True
                if owner.disconnect_error is not None:
                    raise owner.disconnect_error

        sender = Sender()
        self.senders.append(sender)
        return sender


class UploadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = OfflineClient()
        self.temp = tempfile.TemporaryDirectory(prefix="fastupload-test-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "video.mp4"
        self.path.write_bytes(b"abcde")
        self.network = patch.object(transport, "MTProtoSender", self.client.make_sender)
        self.network.start()
        self.addCleanup(self.network.stop)
        self.progress = []
        error_log_patch = patch.object(transport.log, "error")
        self.error_log = error_log_patch.start()
        self.addCleanup(error_log_patch.stop)

    async def upload(self, connections=2, part_size=1024, callback=None):
        return await speed.fasttelethon_upload_file_tuned(
            client=self.client,
            file_path=self.path,
            progress_callback=callback
            or (lambda *values: self.progress.append(values)),
            connections=connections,
            part_size=part_size,
        )

    def assert_closed(self):
        self.assertTrue(self.client.senders)
        self.assertTrue(all(sender.closed for sender in self.client.senders))
        current = asyncio.current_task()
        self.assertEqual(
            [
                task
                for task in asyncio.all_tasks()
                if task is not current and not task.done()
            ],
            [],
        )

    async def test_small_file_handle_and_md5(self):
        result = await self.upload()
        self.assertIsInstance(result, InputFile)
        self.assertEqual(result.parts, 1)
        self.assertEqual(result.name, "video.mp4")
        self.assertEqual(result.md5_checksum, hashlib.md5(b"abcde").hexdigest())
        self.assertEqual(self.progress, [(5, 5)])
        self.assert_closed()

    async def test_large_file_uses_big_requests(self):
        with self.path.open("wb") as stream:
            stream.truncate(10 * 1024 * 1024 + 1)
        result = await self.upload(connections=3, part_size=512 * 1024)
        self.assertIsInstance(result, InputFileBig)
        self.assertEqual(result.parts, 21)
        self.assertEqual(
            sorted(index for index, _, _ in self.client.requests), list(range(21))
        )
        self.assertTrue(
            all(
                kind.__name__ == "SaveBigFilePartRequest"
                for _, _, kind in self.client.requests
            )
        )
        self.assert_closed()

    async def test_false_is_not_a_success_handle(self):
        self.client.results[0] = False
        with self.assertRaisesRegex(RuntimeError, r"part=0.*False"):
            await self.upload()
        self.assertNotIn((5, 5), self.progress)
        self.assert_closed()

    async def test_false_on_reused_connection_names_the_actual_part(self):
        self.path.write_bytes(b"x" * 5121)
        self.client.results[2] = False
        with self.assertRaisesRegex(RuntimeError, r"part=2.*False"):
            await self.upload()
        self.assertNotIn((5121, 5121), self.progress)
        self.assert_closed()

    async def test_only_literal_true_counts_as_confirmation(self):
        for result in (None, 1, "True"):
            with self.subTest(result=result):
                self.client.results[0] = result
                with self.assertRaises(RuntimeError):
                    await self.upload()
        self.assertEqual(self.progress, [])
        self.assert_closed()

    async def test_exception_during_reuse_closes_every_sender(self):
        self.path.write_bytes(b"x" * 4097)
        original = OSError("RPC failed")
        self.client.results[0] = original
        with self.assertRaises(OSError) as caught:
            await self.upload()
        self.assertIs(caught.exception, original)
        self.assert_closed()

    async def test_tail_exception_closes_every_sender(self):
        original = OSError("tail RPC failed")
        self.client.results[0] = original
        with self.assertRaises(OSError) as caught:
            await self.upload()
        self.assertIs(caught.exception, original)
        self.assertNotIn((5, 5), self.progress)
        self.assert_closed()

    async def test_partial_initialization_closes_all_created_senders(self):
        original = ConnectionError("second connection failed")
        self.client.connect_results[1] = original
        with self.assertRaises(ConnectionError) as caught:
            await self.upload(connections=4)
        self.assertIs(caught.exception, original)
        self.assert_closed()

    async def test_cancel_pending_rpc(self):
        self.client.gate = asyncio.Event()
        task = asyncio.create_task(self.upload())
        await asyncio.wait_for(self.client.started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertNotIn((5, 5), self.progress)
        self.assert_closed()

    async def test_cancel_initialization(self):
        self.client.connect_gate = asyncio.Event()
        task = asyncio.create_task(self.upload(connections=3))
        await asyncio.wait_for(self.client.started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_closed()

    async def test_delayed_confirmation_never_reports_queued_bytes(self):
        self.client.gate = asyncio.Event()
        task = asyncio.create_task(self.upload())
        await asyncio.wait_for(self.client.started.wait(), 1)
        self.assertEqual(self.progress, [])
        self.client.gate.set()
        await task
        self.assertEqual(self.progress, [(5, 5)])
        self.assert_closed()

    async def test_cleanup_error_does_not_replace_rpc_error(self):
        original = OSError("original RPC failure")
        self.client.results[0] = original
        self.client.disconnect_error = RuntimeError("disconnect failed")
        with self.assertRaises(OSError) as caught:
            await self.upload()
        self.assertIs(caught.exception, original)
        self.assert_closed()

    async def test_cleanup_error_after_true_does_not_return_handle(self):
        original = RuntimeError("disconnect failed")
        self.client.disconnect_error = original
        with self.assertRaises(RuntimeError) as caught:
            await self.upload()
        self.assertIs(caught.exception, original)
        self.assertNotIn((5, 5), self.progress)
        self.assert_closed()

    async def test_repeated_cancel_waits_for_disconnect(self):
        self.client.gate = asyncio.Event()
        self.client.disconnect_gate = asyncio.Event()
        task = asyncio.create_task(self.upload())
        await asyncio.wait_for(self.client.started.wait(), 1)
        task.cancel("first cancellation")
        await asyncio.wait_for(self.client.disconnected.wait(), 1)
        task.cancel("second cancellation")
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.client.disconnect_gate.set()
        with self.assertRaises(asyncio.CancelledError) as caught:
            await task
        self.assertEqual(str(caught.exception), "first cancellation")
        self.assert_closed()

    async def test_missing_part_is_rejected_at_finish(self):
        uploader = transport.ParallelTransferrer(self.client, 2048)
        await uploader._init_upload(2, 123, 2, False)
        try:
            await uploader.upload(b"x" * 1024)
            with self.assertRaisesRegex(RuntimeError, r"stage=finish.*part=1/2"):
                await uploader.finish_upload()
        finally:
            await uploader.close()
        self.assert_closed()

    async def test_file_size_change_is_not_a_success(self):
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=6)):
            with self.assertRaisesRegex(RuntimeError, "confirmed_bytes=5/6"):
                await self.upload()
        self.assert_closed()

    async def test_read_error_cleans_initialized_connections(self):
        original = OSError("read failed")
        with patch.object(Path, "open", side_effect=original):
            with self.assertRaises(OSError) as caught:
                await self.upload()
        self.assertIs(caught.exception, original)
        self.assert_closed()

    async def test_progress_callback_error_is_observable(self):
        self.path.write_bytes(b"x" * 2049)
        original = RuntimeError("callback failed")

        def callback(current, total):
            raise original

        with self.assertRaises(RuntimeError) as caught:
            await self.upload(callback=callback)
        self.assertIs(caught.exception, original)
        self.assert_closed()

    async def test_async_progress_is_monotonic_and_finishes_after_cleanup(self):
        self.path.write_bytes(b"x" * 3073)
        seen = []

        async def callback(current, total):
            await asyncio.sleep(0)
            seen.append(current)
            if current == total:
                self.assertTrue(all(sender.closed for sender in self.client.senders))

        await self.upload(callback=callback)
        self.assertEqual(seen, [1024, 2048, 3072, 3073])
        self.assert_closed()

    async def test_rpc_error_log_includes_part_parallelism_and_exception(self):
        self.client.results[0] = OSError("offline RPC")
        with self.assertRaises(OSError):
            await self.upload(connections=3)
        log_lines = [str(call) for call in self.error_log.call_args_list]
        self.assertTrue(
            any(
                "stage=upload part=0 connections=3" in line and "OSError" in line
                for line in log_lines
            )
        )
        self.assert_closed()

    async def test_invalid_inputs_open_no_connections(self):
        for connections, part_size in ((0, 1024), (-1, 1024), (2, 0), (2, 513)):
            with self.subTest(connections=connections, part_size=part_size):
                with self.assertRaises(ValueError):
                    await self.upload(connections=connections, part_size=part_size)
        self.path.write_bytes(b"")
        with self.assertRaises(ValueError):
            await self.upload()
        self.assertEqual(self.client.senders, [])


class MainTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_failure_is_separate_from_confirmed_upload(self):
        client = SimpleNamespace(
            start=AsyncMock(),
            disconnect=AsyncMock(),
            get_entity=AsyncMock(return_value=123),
            send_file=AsyncMock(side_effect=OSError("send message failed")),
        )
        args = argparse.Namespace(
            no_proxy=True, recursive=False, limit=1, connections=3
        )
        with tempfile.TemporaryDirectory(prefix="fastupload-main-") as temp:
            path = Path(temp) / "video.mp4"
            path.write_bytes(b"abcde")
            output = io.StringIO()
            environment = {
                "TELEGRAM_API_ID": "123",
                "TELEGRAM_API_HASH": "offline",
                "TELEGRAM_TARGET": "123",
                "TELEGRAM_DOWNLOAD_DIR": temp,
            }
            with (
                patch.dict("os.environ", environment),
                patch.object(speed, "load_dotenv"),
                patch.object(speed, "TelegramClient", return_value=client),
                patch.object(
                    speed,
                    "fasttelethon_upload_file_tuned",
                    AsyncMock(return_value=object()),
                ),
                redirect_stdout(output),
                self.assertRaises(OSError),
            ):
                await speed.main_async(args)
        self.assertIn("上传确认完成:", output.getvalue())
        self.assertIn("stage=send_file", output.getvalue())
        self.assertNotIn("消息发送完成:", output.getvalue())
        self.assertEqual(client.disconnect.await_count, 1)


class ProgressTests(unittest.TestCase):
    def test_rounding_does_not_show_100_before_completion(self):
        output = io.StringIO()
        with redirect_stdout(output):
            callback = speed._make_progress_printer("video", min_interval_sec=0)
            callback(10000000, 10000001)
        self.assertNotIn("100.00%", output.getvalue())


if __name__ == "__main__":
    unittest.main()
