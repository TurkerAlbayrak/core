"""PostgreSQL, Redis and SMTP nodes against real servers on this machine."""

import asyncio
import base64
import contextlib
import ipaddress
import smtplib
import ssl
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import trustme
from sqlalchemy import make_url

from flowcore.config import Environment, Settings
from flowcore.modules.nodes.base import ErrorKind, Item, NodeContext, NodeError, NodeTimeoutError
from flowcore.modules.nodes.builtin.integration.egress import EgressPolicy
from flowcore.modules.nodes.builtin.integration.postgres import PostgresConfig, PostgresNode
from flowcore.modules.nodes.builtin.integration.redis_node import RedisConfig, RedisNode
from flowcore.modules.nodes.builtin.integration.smtp_email import (
    SmtpEmailConfig,
    SmtpEmailNode,
)

pytestmark = pytest.mark.integration

CTX = NodeContext(node_id="n")
LOCAL = EgressPolicy((ipaddress.ip_network("127.0.0.0/8"),))


def ipv4(host: str | None) -> str:
    # CI names its services "localhost", which may resolve to ::1 first.
    return "127.0.0.1" if host in (None, "localhost") else host


# --- PostgreSQL -----------------------------------------------------------------------


@pytest.fixture
def pg(database_url: str) -> dict[str, Any]:
    url = make_url(database_url)
    return {
        "host": ipv4(url.host),
        "port": url.port or 5432,
        "database": url.database,
        "user": url.username,
        "password": url.password or "",
        "ssl": "disable",
    }


async def run_sql(pg: dict[str, Any], query: str, **config: Any) -> list[Item]:
    node = PostgresNode(
        PostgresConfig.model_validate({**pg, "query": query, **config}), policy=LOCAL
    )
    return (await node.run(CTX, [{}])).outputs["main"]


async def test_postgres_rows_become_json_items(pg: dict[str, Any]) -> None:
    query = (
        "select n, $1::text as label, 1.50::numeric as price, '\\x0102'::bytea as raw,"
        " date '2026-12-17' as day, '6a2f41a3-c54c-fce8-32d2-0324e1c32e22'::uuid as id"
        " from generate_series(1, 2) as n"
    )
    rows = await run_sql(pg, query, params=["x"])
    assert rows[1] == {
        "n": 2,
        "label": "x",
        "price": "1.50",
        "raw": "AQI=",
        "day": "2026-12-17",
        "id": "6a2f41a3-c54c-fce8-32d2-0324e1c32e22",
    }


async def test_postgres_execute_mode_returns_the_status(pg: dict[str, Any]) -> None:
    # The test database is recreated for every test session, so a fixed name is safe.
    await run_sql(pg, "create table node_test_items (id int, name text)", mode="execute")
    try:
        insert = "insert into node_test_items values ($1, $2), ($3, $4)"
        status = await run_sql(pg, insert, mode="execute", params=[1, "a", 2, "b"])
        assert status == [{"status": "INSERT 0 2"}]
        rows = await run_sql(pg, "select name from node_test_items order by id")
        assert rows == [{"name": "a"}, {"name": "b"}]
    finally:
        await run_sql(pg, "drop table node_test_items", mode="execute")


@pytest.mark.parametrize(
    ("query", "config", "kind", "message"),
    [
        ("selec 1", {}, ErrorKind.USER, "syntax error"),
        (
            "create table nope (id int)",
            {"read_only": True, "mode": "execute"},
            ErrorKind.PERMANENT,
            "read-only",
        ),
        ("select * from generate_series(1, 3)", {"max_rows": 2}, ErrorKind.USER, "max_rows"),
        (
            "select repeat('x', 600) from generate_series(1, 2)",
            {"max_result_bytes": 1000},
            ErrorKind.USER,
            "max_result_bytes",
        ),
    ],
)
async def test_postgres_errors_are_classified(
    pg: dict[str, Any], query: str, config: dict[str, Any], kind: ErrorKind, message: str
) -> None:
    node = PostgresNode(
        PostgresConfig.model_validate({**pg, "query": query, **config}), policy=LOCAL
    )
    with pytest.raises(Exception, match=message) as caught:
        await node.run(CTX, [{}])
    assert node.classify_error(caught.value) is kind


async def test_postgres_reads_every_row_up_to_the_limit(pg: dict[str, Any]) -> None:
    query = "select n from generate_series(1, 1000) as n"
    rows = await run_sql(pg, query, max_rows=1000)
    assert [row["n"] for row in rows] == list(range(1, 1001))
    assert await run_sql(pg, "select 1 where false") == []


async def test_postgres_stops_reading_a_huge_result_early(pg: dict[str, Any]) -> None:
    # ~100 GB if it were read whole. The sequence shows how far the server got: its
    # changes are not undone by the rollback.
    await run_sql(pg, "create sequence node_test_rows", mode="execute")
    try:
        with pytest.raises(NodeError, match="max_result_bytes"):
            await run_sql(
                pg,
                "select nextval('node_test_rows'), repeat('x', 1000000)"
                " from generate_series(1, 100000)",
            )
        (row,) = await run_sql(pg, "select last_value from node_test_rows")
        assert row["last_value"] <= 3
    finally:
        await run_sql(pg, "drop sequence node_test_rows", mode="execute")


async def test_postgres_undoes_a_statement_whose_rows_exceed_the_limit(
    pg: dict[str, Any],
) -> None:
    await run_sql(pg, "create table node_test_undo (id int)", mode="execute")
    try:
        insert = "insert into node_test_undo select generate_series(1, 3) returning id"
        with pytest.raises(NodeError, match="max_rows"):
            await run_sql(pg, insert, max_rows=2)
        assert await run_sql(pg, "select id from node_test_undo") == []
        assert await run_sql(pg, insert) == [{"id": 1}, {"id": 2}, {"id": 3}]
    finally:
        await run_sql(pg, "drop table node_test_undo", mode="execute")


# --- Redis ----------------------------------------------------------------------------


@pytest.fixture
def redis_server() -> dict[str, Any]:
    url = make_url(Settings(environment=Environment.TEST).redis_url)
    return {"host": ipv4(url.host), "port": url.port or 6379}


async def redis(server: dict[str, Any], operation: str, key: str, **config: Any) -> Any:
    raw = {**server, "operation": operation, "key": key, **config}
    node = RedisNode(RedisConfig.model_validate(raw), policy=LOCAL)
    (item,) = (await node.run(CTX, [{}])).outputs["main"]
    return item["result"]


async def test_redis_commands(redis_server: dict[str, Any]) -> None:
    key = f"flowcore:test:{uuid.uuid4().hex}"
    try:
        assert await redis(redis_server, "set", key, value={"a": [1]}, ttl_seconds=60) is True
        assert await redis(redis_server, "get", key) == '{"a": [1]}'
        assert await redis(redis_server, "get", key, parse_json=True) == {"a": [1]}
        assert await redis(redis_server, "delete", key) == 1
        assert await redis(redis_server, "get", key) is None
        assert await redis(redis_server, "incr", key) == 1
        assert await redis(redis_server, "incr", key) == 2
        await redis(redis_server, "delete", key)
        assert await redis(redis_server, "lpush", key, value="first") == 1
        assert await redis(redis_server, "lpush", key, value="second") == 2
        assert await redis(redis_server, "rpop", key) == "first"
        assert await redis(redis_server, "publish", key, value="hi") == 0  # no subscribers
    finally:
        await redis(redis_server, "delete", key)


async def test_redis_wrong_type_is_permanent(redis_server: dict[str, Any]) -> None:
    key = f"flowcore:test:{uuid.uuid4().hex}"
    await redis(redis_server, "lpush", key, value="x")
    try:
        node = RedisNode(RedisConfig(**redis_server, operation="incr", key=key), policy=LOCAL)
        with pytest.raises(Exception, match="WRONGTYPE") as caught:
            await node.run(CTX, [{}])
        assert node.classify_error(caught.value) is ErrorKind.PERMANENT
    finally:
        await redis(redis_server, "delete", key)


# --- SMTP -----------------------------------------------------------------------------


class FakeSmtpServer:
    """Just enough SMTP to accept a message; STARTTLS if it is given a ``tls`` context."""

    def __init__(self, tls: ssl.SSLContext | None = None) -> None:
        self.tls = tls
        self.logins: list[tuple[str, bool]] = []  # (credentials, encrypted)
        self.envelopes: list[tuple[str, list[str], bytes]] = []
        self.sessions = 0
        self.command_delay = 0.0  # before the reply to every command
        self.accept_delay = 0.0  # between receiving a message and confirming it
        self.drop_message = False  # hang up instead of confirming it
        self.quit_reply = b"221 bye\r\n"

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(ConnectionError):
            await self._session(reader, writer)
        writer.close()

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.sessions += 1
        writer.write(b"220 fake ESMTP\r\n")
        sender, recipients = "", []
        while line := await reader.readline():
            await asyncio.sleep(self.command_delay)
            command = line.decode().strip()
            verb = command.upper()
            if verb.startswith(("EHLO", "HELO")):
                writer.write(b"250-fake\r\n250-AUTH PLAIN\r\n")
                writer.write(b"250 STARTTLS\r\n" if self.tls else b"250 8BITMIME\r\n")
            elif verb == "STARTTLS" and self.tls:
                writer.write(b"220 go ahead\r\n")
                await writer.drain()
                await writer.start_tls(self.tls)
                continue
            elif verb.startswith("AUTH PLAIN "):
                credentials = base64.b64decode(command[11:]).decode().strip("\0")
                self.logins.append((credentials, writer.get_extra_info("ssl_object") is not None))
                accepted = credentials.endswith("right")
                writer.write(b"235 welcome\r\n" if accepted else b"535 bad credentials\r\n")
            elif verb.startswith("MAIL FROM:"):
                sender = command[10:].strip("<> ").split(">")[0]
                writer.write(b"250 OK\r\n")
            elif verb.startswith("RCPT TO:"):
                address = command[8:].strip("<> ")
                if address.startswith("reject"):
                    writer.write(b"550 no such user\r\n")
                else:
                    recipients.append(address)
                    writer.write(b"250 OK\r\n")
            elif verb == "DATA":
                writer.write(b"354 go ahead\r\n")
                await writer.drain()
                data = b""
                while (chunk := await reader.readline()) != b".\r\n":
                    if not chunk:
                        return
                    data += chunk
                self.envelopes.append((sender, recipients, data))
                await asyncio.sleep(self.accept_delay)
                if self.drop_message:
                    return
                writer.write(b"250 queued\r\n")
            elif verb == "QUIT":
                writer.write(self.quit_reply)
                await writer.drain()
                break
            else:
                writer.write(b"502 not implemented\r\n")
            await writer.drain()


@pytest.fixture
async def smtp() -> AsyncIterator[tuple[FakeSmtpServer, int]]:
    fake = FakeSmtpServer()
    server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
    async with server:
        yield fake, server.sockets[0].getsockname()[1]


async def test_smtp_sends_a_message(smtp: tuple[FakeSmtpServer, int]) -> None:
    fake, port = smtp
    config = SmtpEmailConfig(
        host="127.0.0.1",
        port=port,
        security="none",
        from_address="flows@example.com",
        to=["ada@example.com", "reject@example.com"],
        subject="Report ready",
        text="Hello",
        html="<p>Hello</p>",
    )
    (item,) = (await SmtpEmailNode(config, policy=LOCAL).run(CTX, [{}])).outputs["main"]

    assert item == {
        "sent": True,
        "recipients": ["ada@example.com", "reject@example.com"],
        "refused": ["reject@example.com"],
    }
    ((sender, recipients, data),) = fake.envelopes
    assert (sender, recipients) == ("flows@example.com", ["ada@example.com"])
    assert b"Subject: Report ready" in data
    assert b"text/html" in data


def smtp_node(port: int, **config: Any) -> SmtpEmailNode:
    raw = {
        "host": "127.0.0.1",
        "port": port,
        "security": "none",
        "from_address": "flows@example.com",
        "to": ["ada@example.com"],
        "subject": "Report ready",
        **config,
    }
    return SmtpEmailNode(SmtpEmailConfig.model_validate(raw), policy=LOCAL)


async def test_smtp_attempt_that_timed_out_does_not_send_later(
    smtp: tuple[FakeSmtpServer, int],
) -> None:
    fake, port = smtp
    fake.command_delay = 0.15  # EHLO, MAIL, RCPT and DATA: 0.6 s before the message
    node = smtp_node(port, timeout_seconds=10)

    with pytest.raises(NodeTimeoutError) as caught:
        await node.run(CTX, [{}], timeout_seconds=0.3)
    assert node.classify_error(caught.value) is ErrorKind.TRANSIENT  # safe to retry
    await asyncio.sleep(0.8)  # the first attempt would have sent it by now
    assert fake.envelopes == []

    fake.command_delay = 0
    await node.run(CTX, [{}])
    assert len(fake.envelopes) == 1


async def test_smtp_timeout_covers_the_whole_session(smtp: tuple[FakeSmtpServer, int]) -> None:
    fake, port = smtp
    fake.command_delay = 0.15  # each reply arrives well within the timeout
    with pytest.raises(NodeTimeoutError):
        await smtp_node(port, timeout_seconds=0.3).run(CTX, [{}])
    await asyncio.sleep(0.8)
    assert fake.envelopes == []


@pytest.mark.parametrize("fault", ["slow", "hangs up"])
async def test_smtp_does_not_retry_once_the_message_may_have_been_sent(
    smtp: tuple[FakeSmtpServer, int], fault: str
) -> None:
    fake, port = smtp
    fake.accept_delay = 1 if fault == "slow" else 0
    fake.drop_message = fault == "hangs up"
    node = smtp_node(port)
    with pytest.raises(NodeError, match="may have been sent") as caught:
        await node.run(CTX, [{}], timeout_seconds=0.4)
    assert node.classify_error(caught.value) is ErrorKind.PERMANENT
    assert len(fake.envelopes) == 1


async def test_smtp_error_after_the_message_was_accepted_is_ignored(
    smtp: tuple[FakeSmtpServer, int],
) -> None:
    fake, port = smtp
    fake.quit_reply = b"421 too busy to say goodbye\r\n"
    (item,) = (await smtp_node(port).run(CTX, [{}])).outputs["main"]
    assert item["sent"] is True


async def test_smtp_starttls_checks_the_certificate_for_the_host() -> None:
    names: list[str | None] = []

    class RecordingContext(ssl.SSLContext):
        def wrap_socket(self, *args: Any, server_hostname: Any = None, **kwargs: Any) -> Any:
            names.append(server_hostname)
            raise ssl.SSLError("stop here")

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"220 fake\r\n")
        await reader.readline()
        writer.write(b"250-fake\r\n250 STARTTLS\r\n")
        await reader.readline()
        writer.write(b"220 go ahead\r\n")
        await writer.drain()
        await reader.read()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        config = smtp_node(server.sockets[0].getsockname()[1], security="starttls").config
        context = RecordingContext(ssl.PROTOCOL_TLS_CLIENT)
        with pytest.raises(ssl.SSLError, match="stop here"):
            await SmtpEmailNode(config, policy=LOCAL, tls_context=context).run(CTX, [{}])
    assert names == ["127.0.0.1"]


@pytest.fixture(scope="module")
def authority() -> trustme.CA:
    return trustme.CA()


@contextlib.asynccontextmanager
async def tls_server(
    authority: trustme.CA, security: str, name: str = "127.0.0.1"
) -> AsyncIterator[tuple[FakeSmtpServer, int]]:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    authority.issue_cert(name).configure_cert(context)
    fake = FakeSmtpServer(context if security == "starttls" else None)
    server = await asyncio.start_server(
        fake.handle, "127.0.0.1", 0, ssl=context if security == "tls" else None
    )
    async with server:
        yield fake, server.sockets[0].getsockname()[1]


def tls_node(authority: trustme.CA, port: int, security: str, **config: Any) -> SmtpEmailNode:
    trusting = ssl.create_default_context()
    authority.configure_trust(trusting)
    node = smtp_node(port, security=security, username="ada", **config)
    return SmtpEmailNode(node.config, policy=LOCAL, tls_context=trusting)


@pytest.mark.parametrize("security", ["starttls", "tls"])
async def test_smtp_logs_in_and_sends_over_tls(authority: trustme.CA, security: str) -> None:
    async with tls_server(authority, security) as (fake, port):
        node = tls_node(
            authority, port, security, password="right", cc=["b@example.com"], reply_to="c@d.com"
        )
        await node.run(CTX, [{}])

    assert fake.logins == [("ada\0right", True)]
    ((_, recipients, data),) = fake.envelopes
    assert recipients == ["ada@example.com", "b@example.com"]
    assert b"Reply-To: c@d.com" in data


@pytest.mark.parametrize("security", ["starttls", "tls"])
async def test_smtp_timeout_ends_an_encrypted_session(authority: trustme.CA, security: str) -> None:
    async with tls_server(authority, security) as (fake, port):
        fake.command_delay = 0.15
        node = tls_node(authority, port, security, password="right")
        with pytest.raises(NodeTimeoutError):
            await node.run(CTX, [{}], timeout_seconds=0.4)
        await asyncio.sleep(1)
        assert fake.envelopes == []


async def test_smtp_refuses_a_certificate_for_another_name(authority: trustme.CA) -> None:
    async with tls_server(authority, "tls", name="mail.example.com") as (fake, port):
        with pytest.raises(ssl.SSLCertVerificationError):
            await tls_node(authority, port, "tls", password="right").run(CTX, [{}])
    assert fake.logins == []


async def test_smtp_bad_credentials_are_permanent(authority: trustme.CA) -> None:
    async with tls_server(authority, "tls") as (_, port):
        node = tls_node(authority, port, "tls", password="wrong")
        with pytest.raises(smtplib.SMTPAuthenticationError) as caught:
            await node.run(CTX, [{}])
    assert node.classify_error(caught.value) is ErrorKind.PERMANENT


async def test_smtp_unreachable_server_is_transient(unused_tcp_port: int) -> None:
    node = smtp_node(unused_tcp_port, timeout_seconds=5)
    with pytest.raises(Exception, match=r".") as caught:
        await node.run(CTX, [{}])
    assert node.classify_error(caught.value) is ErrorKind.TRANSIENT


async def test_smtp_header_values_cannot_add_headers() -> None:
    with pytest.raises(NodeError, match="Invalid email header") as caught:
        await smtp_node(1, subject="Hi\r\nBcc: x@example.com").run(CTX, [{}])
    assert caught.value.kind is ErrorKind.USER
