"""TCP server tests."""

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from engine import Engine
from protocol import dumps, loads
from server import RedditServer


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = RedditServer(Engine())
        self.port = await self.server.start("127.0.0.1", 0)
        self.task = asyncio.create_task(self.server.serve_until_shutdown())

    async def asyncTearDown(self):
        self.server.shutdown.set()
        for writer in list(self.server.writers):
            try:
                writer.close()
            except Exception:
                pass
        await asyncio.wait_for(self.task, timeout=5)

    async def _open(self):
        return await asyncio.open_connection("127.0.0.1", self.port, limit=2 ** 20)

    async def _rpc(self, reader, writer, payload):
        writer.write(dumps(payload))
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=5)
        return loads(line)

    async def test_bad_json_then_a_real_request(self):
        reader, writer = await self._open()
        writer.write(b"this is not json\n")
        await writer.drain()
        bad = loads(await reader.readline())
        self.assertFalse(bad["ok"])
        pong = await self._rpc(reader, writer, {"id": 2, "op": "ping"})
        self.assertTrue(pong["ok"])
        self.assertTrue(pong["data"]["pong"])
        writer.close()
        await writer.wait_closed()

    async def test_two_clients_register_and_exchange_a_message(self):
        reader_a, writer_a = await self._open()
        reader_b, writer_b = await self._open()
        alice, bob = await asyncio.gather(
            self._rpc(reader_a, writer_a, {"id": 1, "op": "register", "username": "alice", "password": "secret"}),
            self._rpc(reader_b, writer_b, {"id": 1, "op": "register", "username": "bob", "password": "secret"}),
        )
        self.assertTrue(alice["ok"] and bob["ok"])
        await self._rpc(reader_a, writer_a, {"id": 2, "op": "connect", "token": alice["data"]["token"]})
        await self._rpc(reader_b, writer_b, {"id": 2, "op": "connect", "token": bob["data"]["token"]})
        sent = await self._rpc(reader_a, writer_a, {
            "id": 3, "op": "send_dm", "token": alice["data"]["token"], "to": "bob", "body": "hello from alice",
        })
        self.assertTrue(sent["ok"])
        inbox = await self._rpc(reader_b, writer_b, {
            "id": 3, "op": "list_dms", "token": bob["data"]["token"],
        })
        self.assertEqual(inbox["data"]["messages"][0]["body"], "hello from alice")
        writer_a.close()
        writer_b.close()
        await writer_a.wait_closed()
        await writer_b.wait_closed()


if __name__ == "__main__":
    unittest.main()
