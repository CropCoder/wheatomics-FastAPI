"""Server-side script: add SubLocalization to the WheatOmics homepage menu + tool card.

Run on the server (Apache docroot /var/www/html):
    python3 scripts/add_sublocalization_homepage.py

Idempotent: safe to run twice.
"""
import os

NL = chr(10)

NAV_ANCHOR = '<li><a href="https://wheatomics.sdau.edu.cn/wheatPTM/">wheatPTM</a></li>'
NAV_ITEM = '<li><a href="https://wheatomics.sdau.edu.cn/sublocalization/">SubLocalization</a></li>'
CARD = (
    '<a class="tool-card" href="https://wheatomics.sdau.edu.cn/sublocalization/" '
    'data-keywords="subcellular localization deeploc targetp signalp targeting peptide protein">'
    '<span class="tool-icon"><svg class="icon"><use href="#i-pin"/></svg></span>'
    '<span><h3>SubLocalization</h3><p>Subcellular Localization &amp; Targeting Peptides</p></span></a>'
)


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def add_to_header_nav(path: str) -> bool:
    """Add SubLocalization after wheatPTM in the Tools dropdown."""
    if not os.path.exists(path):
        print(f"[skip] {path} not found")
        return False
    t = _read(path)
    if NAV_ITEM in t:
        print(f"[ok] {path} already has the SubLocalization nav item")
        return False
    if NAV_ANCHOR not in t:
        print(f"[ERR] nav anchor not found in {path}")
        return False
    lines = t.split(NL)
    for i, line in enumerate(lines):
        if NAV_ANCHOR in line:
            indent = line[: len(line) - len(line.lstrip())]
            lines.insert(i + 1, indent + NAV_ITEM)
            break
    _write(path, NL.join(lines))
    print(f"[done] header nav updated: {path}")
    return True


def add_card(path: str) -> bool:
    """Add a SubLocalization tool card right after the GeneHub card."""
    if not os.path.exists(path):
        print(f"[skip] {path} not found")
        return False
    t = _read(path)
    if "<h3>SubLocalization</h3>" in t:
        print(f"[ok] {path} already has the SubLocalization card")
        return False
    lines = t.split(NL)
    target = None
    for i, line in enumerate(lines):
        if 'class="tool-card"' in line and "<h3>GeneHub</h3>" in line:
            target = i
            break
    if target is None:
        print(f"[ERR] GeneHub tool-card not found in {path}")
        return False
    indent = lines[target][: len(lines[target]) - len(lines[target].lstrip())]
    lines.insert(target + 1, indent + CARD)
    _write(path, NL.join(lines))
    print(f"[done] tool card added: {path}")
    return True


if __name__ == "__main__":
    docroot = os.environ.get("WHEATOMICS_DOCROOT", "/var/www/html")
    add_to_header_nav(os.path.join(docroot, "index.html"))
    add_card(os.path.join(docroot, "index.html"))
    print("done")
