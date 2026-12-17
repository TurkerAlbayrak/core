"""Outbound connections of nodes, guarded against server-side request forgery (SSRF).

Anyone may register, create a workspace and run an HTTP Request node, then read the
response from the execution's output. Without a guard, that node could reach whatever
the server can: the database, Redis, the cloud metadata service. So:

- Only globally routable addresses are allowed. Loopback, private, link-local (which
  includes the metadata service at 169.254.169.254), shared, reserved and multicast
  ranges are refused, for IPv4 and IPv6, and an IPv4 address mapped into IPv6 is
  judged as the IPv4 address it carries.
- The check is made on the addresses the host name resolves to, not on the URL text,
  and the connection goes to the address that was checked. A name whose DNS answer
  changes between the check and the connection (DNS rebinding) cannot slip through.
  The ``Host`` header and the TLS server name keep the original name, so virtual hosts
  and certificate checks work as before.
- Redirects are not followed (the client is created with ``follow_redirects=False``).
  If they ever are, each hop goes through this transport again and is checked anew.
- Environment proxy settings are ignored, since a proxy would connect on our behalf.

Nodes speaking other protocols (PostgreSQL, Redis, SMTP) call :func:`checked_address`
and connect to the address it returns, under the same rules.

``FLOWCORE_HTTP_NODE_ALLOWED_NETWORKS`` lets local development reach chosen networks.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

import httpx2

from flowcore.config import get_settings
from flowcore.modules.nodes.base import ErrorKind, NodeError

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
type Resolver = Callable[[str, int], Awaitable[list[str]]]


class BlockedAddressError(NodeError):
    def __init__(self, host: str, address: IPAddress) -> None:
        shown = host if host == str(address) else f"{host} ({address})"
        super().__init__(
            f"Requests to {shown} are not allowed: not a public internet address",
            kind=ErrorKind.PERMANENT,
        )


@dataclass(frozen=True, slots=True)
class EgressPolicy:
    allowed_networks: tuple[IPNetwork, ...] = ()

    def is_allowed(self, address: IPAddress) -> bool:
        if any(address in network for network in self.allowed_networks):
            return True
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            return self.is_allowed(address.ipv4_mapped)
        return address.is_global and not address.is_multicast


async def resolve(host: str, port: int) -> list[str]:
    """Every address ``host`` resolves to, in the resolver's order."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def _parse(addresses: Iterable[str]) -> list[IPAddress]:
    # A link-local IPv6 answer may carry a zone ("fe80::1%eth0"); the zone is irrelevant.
    return [ipaddress.ip_address(address.split("%", 1)[0]) for address in addresses]


def default_policy() -> EgressPolicy:
    return EgressPolicy(tuple(get_settings().http_node_allowed_networks))


async def checked_address(
    host: str, port: int, policy: EgressPolicy, *, resolver: Resolver = resolve
) -> str:
    """The address to connect to for ``host``; raises if any of its addresses is refused.

    Connecting to the returned address, not to ``host`` again, keeps a changed DNS
    answer from slipping past the check.
    """
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = _parse(await resolver(host, port))
        except OSError as exc:
            raise NodeError(f"Cannot resolve {host}: {exc}", kind=ErrorKind.TRANSIENT) from exc
    if not addresses:
        raise NodeError(f"Cannot resolve {host}", kind=ErrorKind.TRANSIENT)
    for address in addresses:
        if not policy.is_allowed(address):
            raise BlockedAddressError(host, address)
    return str(addresses[0])


class GuardedTransport(httpx2.AsyncBaseTransport):
    """Checks where a request would go, then connects to exactly that address."""

    def __init__(
        self,
        policy: EgressPolicy,
        *,
        inner: httpx2.AsyncBaseTransport | None = None,
        resolver: Resolver = resolve,
    ) -> None:
        self._policy = policy
        self._inner = inner or httpx2.AsyncHTTPTransport()
        self._resolve = resolver

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        host = url.host
        try:
            addresses = [ipaddress.ip_address(host)]
            literal = True
        except ValueError:
            port = url.port or (443 if url.scheme == "https" else 80)
            try:
                addresses = _parse(await self._resolve(host, port))
            except OSError as exc:
                raise httpx2.ConnectError(f"Cannot resolve {host}: {exc}", request=request) from exc
            literal = False
        if not addresses:
            raise httpx2.ConnectError(f"Cannot resolve {host}", request=request)

        # Every answer must be allowed: a name with one public and one internal
        # address would otherwise reach the internal one on some attempts.
        for address in addresses:
            if not self._policy.is_allowed(address):
                raise BlockedAddressError(host, address)

        if not literal:
            request.url = url.copy_with(host=str(addresses[0]))
            if url.scheme == "https":
                request.extensions = {**request.extensions, "sni_hostname": host}
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
