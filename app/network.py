import ipaddress
import threading
from dataclasses import dataclass

# Standards-defined private ranges, NOT an assumed user's LAN subnet.
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
VIRTUAL_WORDS = ("vpn", "hyper-v", "vethernet", "virtual", "vmware", "virtualbox", "wsl", "tap-", "tun", "wireguard", "tailscale", "zerotier", "loopback")


@dataclass(frozen=True)
class Candidate:
    guid: str
    alias: str
    ip: str
    prefix: int
    physical: bool
    gateway: bool
    metric: int
    profile: str
    virtual: bool

    @property
    def subnet(self):
        return ipaddress.ip_network(f"{self.ip}/{self.prefix}", strict=False)

    @property
    def url(self):
        return f"http://{self.ip}:8765"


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
            virtual = not bool(row.get("physical")) or any(w in label for w in VIRTUAL_WORDS)
            out.append(Candidate(str(row["guid"]), str(row["alias"]), str(ip), prefix,
                                 bool(row.get("physical")), bool(row.get("gateway")),
                                 int(row.get("metric", 9999)), str(row.get("profile", "Unknown")), virtual))
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(set(out), key=lambda c: (c.profile != "Private", c.virtual, not c.gateway, c.metric, c.alias, c.ip))


def automatic_choice(items, preferred=""):
    saved = next((x for x in items if x.guid == preferred), None)
    physical = [x for x in items if not x.virtual]
    return saved or next((x for x in physical if x.profile == "Private"), None) or next(iter(physical), None)


class NetworkInfo:
    """Address hints only. Windows Firewall controls network access."""
    def __init__(self):
        self.lock = threading.RLock()
        self.selected, self.firewall = None, None
        self.detail = "正在检测网络"

    def update(self, selected, firewall, detail=""):
        with self.lock:
            self.selected, self.firewall, self.detail = selected, firewall, detail

    def discovery_failed(self):
        # Preserve the last address as a hint. Never interrupt a working HTTP
        # connection just because a Windows discovery command failed.
        with self.lock:
            self.detail = "地址重新检测暂时失败，服务继续运行；显示的是上次检测的地址。"

    def public(self):
        with self.lock:
            c = self.selected
            return {"urls": [c.url] if c else [], "address_detected": c is not None,
                    "firewall_configured": self.firewall, "message": self.detail}
