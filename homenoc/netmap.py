"""Draw the network as a standalone SVG: router, switches, and what is on each port."""

from __future__ import annotations

from html import escape

from homenoc.topology import Client, Snapshot, tree

ROW, COL, BOX_W, HEAD = 19, 330, 270, 30
MAX_ROWS = 12
CSS = """
svg{font:13px ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg)}
svg{--bg:#f6f6f4;--card:#fff;--line:#d5d5d0;--ink:#191919;--dim:#666;--accent:#257de0;--new:#b45309}
@media (prefers-color-scheme:dark){
svg{--bg:#111;--card:#191919;--line:#3a3a3a;--ink:#efefef;--dim:#9c9c9c;--accent:#4d9cf0;--new:#f0a040}}
.card{fill:var(--card);stroke:var(--line)}.wire{fill:none;stroke:var(--accent);stroke-width:2}
.t{fill:var(--ink)}.b{font-weight:650}.d{fill:var(--dim);font-size:12px}.p{fill:var(--accent);font-size:12px;font-weight:600}.n{fill:var(--new)}
"""


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def render(snap: Snapshot, title: str = "") -> str:
    where = tree(snap)
    children: dict[str, list[tuple[str, str]]] = {}     # device -> [(port, switch)]
    for switch, path in snap.switches.items():
        if path:
            children.setdefault(path[-1][0], []).append((path[-1][1], switch))
    shapes: list[str] = []
    size = {"w": 0, "h": 0}

    def card(device: str, depth: int, top: int) -> int:
        """Draw a device and everything below it; returns the y below its subtree."""
        x, y = 24 + depth * COL, top
        ports = where.get(device, {})
        links = dict(sorted(children.get(device, [])))
        rows: list[tuple[str, str, str]] = []     # (kind, left, right)
        anchors: dict[str, int] = {}
        for port in sorted({*ports, *links}):
            label = snap.port_labels.get(port, "") if device == snap.router else ""
            label = label or links.get(port, "")
            anchors[port] = len(rows)
            rows.append(("port", port, _clip(label, 26)))
            clients: list[Client] = ports.get(port, [])
            for c in clients[:MAX_ROWS]:
                rows.append(("new" if not c.known else "client", _clip(c.name, 24), c.ip or ""))
            if len(clients) > MAX_ROWS:
                rows.append(("more", f"and {len(clients) - MAX_ROWS} more", ""))
        height = HEAD + max(1, len(rows)) * ROW + 12
        shapes.append(f'<rect class="card" x="{x}" y="{y}" width="{BOX_W}" height="{height}" rx="8"/>')
        shapes.append(f'<text class="t b" x="{x + 14}" y="{y + 21}">{escape(device)}</text>')
        for i, (kind, left, right) in enumerate(rows):
            ty = y + HEAD + i * ROW + 14
            cls = {"port": "p", "more": "d", "new": "t n"}.get(kind, "t")
            shapes.append(f'<text class="{cls}" x="{x + (14 if kind == "port" else 28)}" y="{ty}">{escape(left)}</text>')
            if right:
                shapes.append(f'<text class="d" x="{x + BOX_W - 14}" y="{ty}" text-anchor="end">{escape(right)}</text>')
        size["w"], size["h"] = max(size["w"], x + BOX_W + 24), max(size["h"], y + height + 24)
        below = top
        for port, switch in links.items():
            sy = y + HEAD + anchors[port] * ROW + 10
            ex, ey = x + COL, below + 17
            mid = x + BOX_W + (COL - BOX_W) / 2
            shapes.append(f'<path class="wire" d="M{x + BOX_W} {sy}C{mid} {sy} {mid} {ey} {ex} {ey}"/>')
            below = card(switch, depth + 1, below) + 20
        return max(y + height, below - 20)

    head = 44 if title else 24
    card(snap.router, 0, head)
    unknown = sum(1 for c in snap.clients.values() if not c.known)
    caption = f"{len(snap.clients)} devices" + (f", {unknown} not in the inventory (orange)" if unknown else "")
    text = (f'<text class="t b" x="24" y="28" font-size="16">{escape(title)}</text>'
            f'<text class="d" x="{size["w"] - 24}" y="28" text-anchor="end">{caption}</text>') if title else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size["w"]} {size["h"]}" width="{size["w"]}" '
            f'height="{size["h"]}" role="img" aria-label="{escape(title or "Network map")}"><style>{CSS}</style>'
            f'<rect width="100%" height="100%" fill="var(--bg)"/>{text}{"".join(shapes)}</svg>\n')
