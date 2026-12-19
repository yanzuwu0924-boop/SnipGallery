import ipaddress
import threading
from dataclasses import dataclass
from config import PORT

# Standards-defined private ranges, NOT an assumed user's LAN subnet.
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
VIRTUAL_WORDS = ("vpn", "hyper-v", "vethernet", "virtual", "vmware", "virtualbox", "wsl", "tap-", "tun", "wireguard", "tailscale", "zerotier", "loopback")


@dataclass(frozen=True)
class Candidate:
    alias: str
    ip: str
    prefix: int
    gateway: bool
    metric: int
    profile: str

    @property
    def subnet(self):
        return ipaddress.ip_network(f"{self.ip}/{self.prefix}", strict=False)

    @property
    def url(self):
        return f"http://{self.ip}:{PORT}"


def candidates(rows):
    out = []
    for row in rows or []:
        try:
            ip = ipaddress.IPv4Address(row["ip"])
            prefix = int(row["prefix"])
            subnet = ipaddress.ip_network(f"{ip}/{prefix}", strict=False)
            if row.get("status") != "Up" or row.get("state") != "Preferred":
                continue
            # Only suggest valid private IPv4 addresses. This is discovery,
            # not a filter on incoming HTTP requests.
            if not any(ip in p and subnet.subnet_of(p) for p in PRIVATE):
                continue
            if prefix < 31 and ip in (subnet.network_address, subnet.broadcast_address):
                continue
            label = (str(row.get("alias", "")) + " " + str(row.get("description", ""))).lower()
            if not row.get("physical") or any(w in label for w in VIRTUAL_WORDS):
                continue
            out.append(Candidate(str(row["alias"]), str(ip), prefix, bool(row.get("gateway")),
                                 int(row.get("metric", 9999)), str(row.get("profile", "Unknown"))))
        except (ValueError, KeyError, TypeError):
            continue
    out.sort(key=lambda c: (c.profile != "Private", not c.gateway, c.metric, c.alias, c.ip))
    unique = {}
    for item in out:
        unique.setdefault(item.ip, item)
    return list(unique.values())


class NetworkInfo:
    """Address hints only. Network access follows the host's system policy."""
    def __init__(self):
        self.lock = threading.RLock()
        self.urls = ()
        self.detail = "正在检测网络"

    def update(self, addresses, detail=""):
        with self.lock:
            self.urls = tuple(item.url for item in addresses)
            self.detail = detail

    def discovery_failed(self):
        # Preserve the last address as a hint. Never interrupt a working HTTP
        # connection just because a Windows discovery command failed.
        with self.lock:
            self.detail = "网络检测失败，正在重试。" + ("当前显示上次检测的地址。" if self.urls else "")

    def public(self):
        with self.lock:
            return {"urls": list(self.urls), "address_detected": bool(self.urls),
                    "message": self.detail}
