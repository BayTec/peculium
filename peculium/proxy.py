import ipaddress

from django.conf import settings


_FORWARDED_HEADERS = (
    "HTTP_X_FORWARDED_HOST",
    "HTTP_X_FORWARDED_PROTO",
    "HTTP_X_FORWARDED_FOR",
    "HTTP_X_FORWARDED_PORT",
)


def _parse_trusted_networks(values):
    networks = []
    for raw in values or ():
        item = str(raw).strip()
        if not item:
            continue
        networks.append(ipaddress.ip_network(item, strict=False))
    return networks


class TrustedProxyMiddleware:
    """Strip X-Forwarded-* headers unless REMOTE_ADDR is in TRUSTED_PROXY_IPS."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        trusted_networks = _parse_trusted_networks(
            getattr(settings, "TRUSTED_PROXY_IPS", ())
        )
        if not self._is_trusted_proxy(request.META.get("REMOTE_ADDR"), trusted_networks):
            for header in _FORWARDED_HEADERS:
                request.META.pop(header, None)
        return self.get_response(request)

    @staticmethod
    def _is_trusted_proxy(remote_addr, trusted_networks):
        if not trusted_networks or not remote_addr:
            return False
        try:
            addr = ipaddress.ip_address(remote_addr.strip())
        except ValueError:
            return False
        return any(addr in network for network in trusted_networks)
