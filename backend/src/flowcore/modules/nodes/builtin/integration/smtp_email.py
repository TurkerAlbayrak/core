"""SMTP Email: sends one email through an SMTP server the workflow names.

``security`` is ``starttls`` (port 587), ``tls`` (port 465) or ``none``. The host goes
through the SSRF guard (egress.py); the socket connects to the checked address while
TLS still verifies the certificate against the host name, so nothing is lost.

Header values cannot carry line breaks (the email library refuses them), so a subject
or address built from an expression cannot inject extra headers or recipients.

The SMTP session runs in a thread, which cannot be cancelled. When the node times out or
is interrupted, its connection is cut instead, so the thread stops and a retry cannot
race an attempt that is still sending. Once the message itself is on its way nobody can
tell whether the server accepted it; losing the connection from then on is a permanent
error, because a retry might deliver the email twice.

Like the PostgreSQL node, the password is part of the config until encrypted
credentials arrive (Day 21).
"""

import asyncio
import contextlib
import smtplib
import socket
import ssl
import threading
from email.message import EmailMessage
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    NodeTimeoutError,
)
from flowcore.modules.nodes.builtin.integration.egress import (
    EgressPolicy,
    checked_address,
    default_policy,
)

# Deliberately loose: the server decides what it accepts. No spaces or line breaks.
Address = Annotated[str, StringConstraints(pattern=r"^[^\s@]+@[^\s@]+$", max_length=320)]

_TIMEOUT_MARGIN_SECONDS = 5


class SmtpEmailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "tls", "none"] = "starttls"
    username: str | None = Field(default=None, max_length=320)
    password: str | None = Field(default=None, max_length=1000)
    from_address: Address
    to: list[Address] = Field(min_length=1, max_length=50)
    cc: list[Address] = Field(default_factory=list, max_length=50)
    reply_to: Address | None = None
    subject: str = Field(max_length=998)
    text: str = Field(default="", max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    timeout_seconds: float = Field(default=30, gt=0, le=120)


class _PinnedSMTP(smtplib.SMTP):
    """Connects to a checked address; STARTTLS still checks the certificate for the name.

    :meth:`abort` may be called from another thread: nothing is sent after it returned,
    and ``handed_over`` then says for good whether sending the message had begun.
    """

    def __init__(self, address: str, **kwargs: Any) -> None:
        self._address = address
        self._abort_lock = threading.Lock()
        self._aborted = False
        self.handed_over = False
        super().__init__(**kwargs)

    def send(self, s: Any) -> None:
        with self._abort_lock:
            if self._aborted:
                raise smtplib.SMTPServerDisconnected("The session was aborted")
            if isinstance(s, bytes):  # commands are str, only the message is bytes
                self.handed_over = True
        super().send(s)

    def abort(self) -> None:
        with self._abort_lock:
            self._aborted = True
            sock = self.sock
        if sock is not None:
            # Wakes the thread if it waits for the server. Not SSLSocket.shutdown(), which
            # drops the TLS layer first: a write in progress could go out unencrypted.
            with contextlib.suppress(OSError):
                socket.socket.shutdown(sock, socket.SHUT_RDWR)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        # starttls() checks the certificate for ``_host``, which only the constructor sets,
        # and only if it is to connect at once.
        self._host = host
        return socket.create_connection((self._address, port), timeout, self.source_address)


class _PinnedSMTPSSL(_PinnedSMTP, smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        sock = socket.create_connection((self._address, port), timeout, self.source_address)
        # ``host`` is the name connect() was given, so the certificate is checked for it.
        return self.context.wrap_socket(sock, server_hostname=host)


def build_message(config: SmtpEmailConfig) -> EmailMessage:
    """The message; raises ``ValueError`` for header values with line breaks."""
    message = EmailMessage()
    message["From"] = config.from_address
    message["To"] = ", ".join(config.to)
    if config.cc:
        message["Cc"] = ", ".join(config.cc)
    if config.reply_to:
        message["Reply-To"] = config.reply_to
    message["Subject"] = config.subject
    message.set_content(config.text)
    if config.html is not None:
        message.add_alternative(config.html, subtype="html")
    return message


class SmtpEmailNode(Node[SmtpEmailConfig]):
    type = "integration.smtp_email"
    category = NodeCategory.INTEGRATION
    title = "Send Email (SMTP)"
    description = "Sends an email through an SMTP server."
    config_model = SmtpEmailConfig
    default_timeout_seconds = 30 + _TIMEOUT_MARGIN_SECONDS
    max_concurrency = 5

    def __init__(
        self,
        config: SmtpEmailConfig,
        *,
        policy: EgressPolicy | None = None,
        tls_context: ssl.SSLContext | None = None,
    ) -> None:
        super().__init__(config)
        self._policy = policy  # tests allow a local server
        self._tls_context = tls_context  # tests trust their own certificate

    def default_timeout(self) -> float:
        return self.config.timeout_seconds + _TIMEOUT_MARGIN_SECONDS

    def classify_error(self, exc: Exception) -> ErrorKind:
        match exc:
            case smtplib.SMTPResponseException() if 400 <= exc.smtp_code < 500:
                return ErrorKind.TRANSIENT  # e.g. greylisting, mailbox busy
            case smtplib.SMTPServerDisconnected() | smtplib.SMTPConnectError():
                return ErrorKind.TRANSIENT
            case smtplib.SMTPException():
                return ErrorKind.PERMANENT  # authentication, refused recipients, 5xx
            case OSError():
                return ErrorKind.TRANSIENT
        return super().classify_error(exc)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        try:
            message = build_message(config)
        except ValueError as exc:
            raise NodeError(f"Invalid email header: {exc}", kind=ErrorKind.USER) from exc
        address = await checked_address(config.host, config.port, self._policy or default_policy())
        client = self._client(address)
        try:
            # The socket timeout applies to each command; this one to all of them together.
            async with asyncio.timeout(config.timeout_seconds):
                refused = await self._deliver(client, message)
        except TimeoutError as exc:
            raise NodeTimeoutError(config.timeout_seconds) from exc
        recipients = [*config.to, *config.cc]
        return NodeResult.main(
            [{"sent": True, "recipients": recipients, "refused": sorted(refused)}]
        )

    def _client(self, address: str) -> _PinnedSMTP:
        timeout = self.config.timeout_seconds
        if self.config.security == "tls":
            return _PinnedSMTPSSL(address, timeout=timeout, context=self._context())
        return _PinnedSMTP(address, timeout=timeout)

    def _context(self) -> ssl.SSLContext:
        return self._tls_context or ssl.create_default_context()

    async def _deliver(self, client: _PinnedSMTP, message: EmailMessage) -> dict[str, Any]:
        """Send in a thread; cancelling this ends the session, not only the wait for it."""
        try:
            return await asyncio.to_thread(self._send, client, message)
        except asyncio.CancelledError as exc:
            client.abort()
            if client.handed_over:
                raise _unknown_outcome() from exc
            raise

    def _send(self, client: _PinnedSMTP, message: EmailMessage) -> dict[str, Any]:
        config = self.config
        try:
            client.connect(config.host, config.port)
            if config.security == "starttls":
                client.starttls(context=self._context())
            if config.username:
                client.login(config.username, config.password or "")
            refused: dict[str, Any] = client.send_message(message)
            # Accepted: whatever goes wrong while saying goodbye must not fail the node.
            with contextlib.suppress(smtplib.SMTPException, OSError):
                client.putcmd("QUIT")
        except (smtplib.SMTPServerDisconnected, OSError) as exc:
            # An SMTPException is an OSError too: the server's own refusals pass through.
            lost = isinstance(exc, smtplib.SMTPServerDisconnected) or not isinstance(
                exc, smtplib.SMTPException
            )
            if client.handed_over and lost:
                raise _unknown_outcome() from exc
            raise
        finally:
            client.close()
        return refused


def _unknown_outcome() -> NodeError:
    return NodeError(
        "The connection ended before the server confirmed the email; it may have been sent",
        kind=ErrorKind.PERMANENT,
    )
