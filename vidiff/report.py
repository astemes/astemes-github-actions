"""Reads what LabVIEW writes about a VI, and renders the HTML report and its Markdown summary."""
import base64
import html
import pathlib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

PROJECT_TYPES = {".lvproj", ".lvclass", ".lvlib", ".xctl"}
AREAS = (("Front panel", "fpChanges/funcChanges", "fpChanges/cosmChanges", "fp"),
         ("Block diagram", "bdChanges/funcChanges", "bdChanges/cosmChanges", "bd"))
MAX_IMAGE_PAIRS = 40           # per VI
MAX_EMBEDDED = 40_000_000      # characters of image data in the whole report
MAX_TEXT_LINES = 150

esc = html.escape


# ---- Reading ------------------------------------------------------------------------------------

def read_text(path):
    # LabVIEW passes text on as it is stored in the VI, which is the Windows code page for older VIs.
    data = pathlib.Path(path).read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def read_image(folder, name):
    path = (folder / name).resolve() if name else None
    if path and path.is_relative_to(folder.resolve()) and path.is_file():
        return base64.b64encode(path.read_bytes()).decode("ascii")
    return None


def read_comparison(path):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|&#(?:[0-8]|1[124-9]|2\d|3[01]);", "", read_text(path))
    root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text))
    compared = root.find("./detailInfo/comparedVIs")
    if compared is None:
        raise ValueError("LabVIEW wrote a report without a comparison")
    changes, cosmetic = [], []
    for area, functional, minor, overview in AREAS:
        found = compared.findall(functional)
        for change in found:
            changes.append({"area": area, "text": describe(change),
                            "images": [read_image(path.parent, change.get(f"imagePath{side}")) for side in (1, 2)]})
        moved = [describe(change) for change in compared.findall(minor)]
        if moved:
            images = None
            if not found:
                images = [read_image(path.parent / "comparison_files", f"{overview}_{side}.png") for side in (1, 2)]
            cosmetic.append({"area": area, "texts": moved, "images": images})
    for change in compared.findall("attrChanges/attrChange"):
        changes.append({"area": "VI properties", "text": describe(change), "images": [None, None]})
    return {"changes": changes, "cosmetic": cosmetic}


def describe(change):
    label = change.get("objLabel")
    parts = [change.get("objType") or change.get("attrType"), f"“{label}”" if label else ""]
    detail, kind = change.get("detailDesc") or "", change.get("diffType") or ""
    parts.append(detail if detail.startswith(kind) else f"{kind} {detail}")
    text = " ".join(part.strip() for part in parts if part and part.strip())
    return text[:1].upper() + text[1:] if text else "Changed"


class PrintParser(HTMLParser):
    """Takes the description and the pictures out of a printed VI, and leaves everything else."""

    def __init__(self):
        super().__init__()
        self.section, self.heading, self.description = "", False, []
        self.images = {"Connector Pane": [], "Front Panel": [], "Block Diagram": []}

    def handle_starttag(self, tag, attrs):
        if tag in ("h2", "h3"):
            self.heading, self.section = True, ""
        elif tag == "img" and self.section in self.images:
            found = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/=\s]+)", dict(attrs).get("src") or "")
            if found:
                self.images[self.section].append(re.sub(r"\s", "", found.group(1)))
        elif tag == "p" and self.section == "description":
            self.description.append("\n")

    def handle_endtag(self, tag):
        if tag in ("h2", "h3"):
            self.heading = False
            self.section = "description" if tag == "h2" else self.section.strip()

    def handle_data(self, data):
        if self.heading:
            self.section += data
        elif self.section == "description":
            self.description.append(data)


def read_print(path):
    parser = PrintParser()
    parser.feed(read_text(path))
    parser.close()
    if not any(parser.images.values()):
        raise ValueError("LabVIEW printed the VI without pictures")
    description = re.sub(r"\n\s*\n+", "\n\n", "".join(parser.description)).strip()
    return {"description": description, "prints": parser.images}


# ---- Counting -----------------------------------------------------------------------------------

def outcome(file):
    """One of error, added, deleted, changed, cosmetic, same."""
    result = file["result"]
    if "error" in result:
        return "error"
    if file["status"] in ("added", "deleted"):
        return file["status"]
    return "changed" if result["changes"] else "cosmetic" if result["cosmetic"] else "same"


ORDER = ("changed", "added", "deleted", "error", "cosmetic", "same")
LABELS = {"changed": "Changed", "added": "New", "deleted": "Deleted", "error": "Not compared",
          "cosmetic": "Layout only", "same": "No difference"}


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def note(file):
    kind = outcome(file)
    if kind == "error":
        text = file["result"]["error"]
    elif kind == "changed":
        text = plural(len(file["result"]["changes"]), "change")
    elif kind == "cosmetic":
        text = plural(sum(len(area["texts"]) for area in file["result"]["cosmetic"]), "object") + " moved or resized"
    else:
        text = {"same": "the file changed, but LabVIEW finds no difference"}.get(kind, "")
    if file["status"] == "renamed":
        text = "" if kind == "same" else text + ", "
        text += f"renamed from {file['old_path']}"
    return text


def split(files):
    vis = sorted((file for file in files if "result" in file),
                 key=lambda file: (ORDER.index(outcome(file)), file["path"].lower()))
    return vis, [file for file in files if "result" not in file]


def headline(vis):
    counts = {kind: sum(outcome(file) == kind for file in vis) for kind in ORDER}
    return ", ".join(f"{count} {LABELS[kind].lower()}" for kind, count in counts.items() if count)


# ---- Markdown -----------------------------------------------------------------------------------

def plain(text):
    # Text from the repository must not turn into Markdown, a mention or a new table cell.
    return re.sub(r"([|\\`*_\[\]@~#:])", lambda found: f"&#{ord(found.group(1))};",
                  html.escape(re.sub(r"\s+", " ", text), quote=False).replace("&", "\0")).replace("\0", "&")


def markdown(files, info, limit=50):
    vis, _ = split(files)
    lines = [f"**{plural(len(vis), 'VI')}** between {info['base'][:9]} and {info['head'][:9]}: {headline(vis)}.",
             "", "| VI | | |", "|---|---|---|"]
    for file in vis[:limit]:
        lines.append(f"| <code>{plain(file['path'])}</code> | {LABELS[outcome(file)]} | {plain(note(file))} |")
    if len(vis) > limit:
        lines.append(f"\nand {len(vis) - limit} more in the report.")
    return "\n".join(lines) + "\n"


# ---- HTML ---------------------------------------------------------------------------------------

class Page:
    def __init__(self):
        self.parts, self.embedded = [], 0

    def add(self, text):
        self.parts.append(text)

    def image(self, data, alt):
        if data is None:
            return '<p class="none">No picture</p>'
        if self.embedded + len(data) > MAX_EMBEDDED:
            return '<p class="none">Picture left out, the report would get too large</p>'
        self.embedded += len(data)
        return f'<div class="scroll"><img alt="{esc(alt)}" src="data:image/png;base64,{data}"></div>'

    def pair(self, images):
        if images and any(images):
            self.add('<div class="pair">')
            for label, data in zip(("Before", "After"), images):
                self.add(f"<figure><figcaption>{label}</figcaption>{self.image(data, label)}</figure>")
            self.add("</div>")


def render(files, info):
    vis, others = split(files)
    page = Page()
    title = f"{info['repository']}: VI changes"
    page.add(f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
             f'<meta name="viewport" content="width=device-width, initial-scale=1">'
             f"<title>{esc(title)}</title><style>{STYLE}</style></head><body>")
    page.add(f"<header><h1>{esc(info['repository'])}</h1><p>{esc(info['title'])}</p>"
             f"<p class=\"muted\">Commit {info['head'][:9]} compared with {info['base'][:9]}. "
             f"{plural(len(vis), 'VI')}: {esc(headline(vis))}.</p>"
             '<fieldset><legend>Pictures</legend>'
             '<label><input type="radio" name="view" id="side" checked> Side by side</label>'
             '<label><input type="radio" name="view" id="full"> Full size, one above the other</label>'
             "</fieldset></header>")
    page.add('<div class="columns"><nav aria-label="Changed VIs">')
    for kind in ORDER:
        listed = [(index, file) for index, file in enumerate(vis) if outcome(file) == kind]
        if listed:
            page.add(f"<h2>{LABELS[kind]} <span>{len(listed)}</span></h2><ul>")
            for index, file in listed:
                folder, _, name = file["path"].rpartition("/")
                page.add(f'<li><a href="#vi{index}" title="{esc(file["path"])}">{esc(name)}'
                         f"<small>{esc(folder)}</small></a></li>")
            page.add("</ul>")
    if others:
        page.add(f'<h2><a href="#others">Other files</a> <span>{len(others)}</span></h2>')
    page.add("</nav><main>")
    for index, file in enumerate(vis):
        render_vi(page, index, file)
    if others:
        render_others(page, others, info)
    page.add(f"<footer>Made with {esc(info['image'])}. A question mark in a diagram is a VI that is not in the "
             "repository, for example from a driver or a package.</footer></main></div></body></html>\n")
    return "\n".join(page.parts)


def render_vi(page, index, file):
    kind, result = outcome(file), file["result"]
    folder, _, name = file["path"].rpartition("/")
    page.add(f'<section id="vi{index}"><h2>{esc(name)} <span class="badge {kind}">{LABELS[kind]}</span></h2>'
             f'<p class="muted">{esc(folder)}</p>')
    if note(file) and kind != "changed" or file["status"] == "renamed":
        page.add(f"<p>{esc(note(file)[:1].upper() + note(file)[1:])}</p>")
    if "prints" in result:
        if result["description"]:
            page.add(f'<p class="description">{esc(result["description"])}</p>')
        for heading, images in result["prints"].items():
            if images:
                page.add(f"<h3>{heading}</h3>{page.image(images[0], heading)}")
            if len(images) > 1:
                page.add(f"<details><summary>{plural(len(images) - 1, 'hidden frame')}</summary>")
                for image in images[1:]:
                    page.add(page.image(image, heading))
                page.add("</details>")
    for number, change in enumerate(result.get("changes", ())):
        page.add(f"<details open><summary><b>{change['area']}</b> {esc(change['text'])}</summary>")
        if number < MAX_IMAGE_PAIRS:
            page.pair(change["images"])
        page.add("</details>")
    for area in result.get("cosmetic", ()):
        page.add(f"<details{' open' if area['images'] else ''}><summary><b>{area['area']}</b> "
                 f"{plural(len(area['texts']), 'object')} moved or resized</summary><ul>")
        page.add("".join(f"<li>{esc(text)}</li>" for text in area["texts"]) + "</ul>")
        page.pair(area["images"])
        page.add("</details>")
    page.add("</section>")


def render_others(page, others, info):
    page.add('<section id="others"><h2>Other files</h2>')
    for file in others:
        name = file["path"]
        if file["status"] == "renamed":
            name = f"{file['old_path']} → {name}"
        if file["submodule"]:
            text = f"Submodule {name}, {file['old_id'][:9]} → {file['new_id'][:9]}"
        else:
            text = f"{name}, {file['status']}"
        lines = []
        if file["status"] in ("modified", "renamed") and pathlib.PurePosixPath(file["path"]).suffix.lower() in PROJECT_TYPES:
            lines = info["text_diff"](file).splitlines()
            start = next((number for number, line in enumerate(lines) if line.startswith("@@")), len(lines))
            lines = lines[start:]
        if not lines:
            page.add(f"<p>{esc(text)}</p>")
            continue
        page.add(f"<details><summary>{esc(text)}</summary><pre>")
        for line in lines[:MAX_TEXT_LINES]:
            kind = {"+": "ins", "-": "del"}.get(line[:1], "span")
            page.add(f"<{kind}>{esc(line[:300])}{'…' if len(line) > 300 else ''}</{kind}>")
        if len(lines) > MAX_TEXT_LINES:
            page.add(f"<span>… {len(lines) - MAX_TEXT_LINES} more lines</span>")
        page.add("</pre></details>")
    page.add("</section>")


# No scripts and no linked files: the report must open from GitHub, from a mail and from a disk.
STYLE = """
:root{color-scheme:light dark;--line:light-dark(#d5d9de,#363c44);--soft:light-dark(#f4f6f8,#1b2027);
--text:light-dark(#1d2329,#e4e8ec);--muted:light-dark(#5b6570,#98a2ad);--page:light-dark(#fff,#12161b)}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,sans-serif;color:var(--text);background:var(--page)}
header{padding:20px 24px;border-bottom:1px solid var(--line)}h1{font-size:22px;margin:0}header p{margin:2px 0}
.muted,.none,footer{color:var(--muted)}fieldset{border:0;padding:0;margin:12px 0 0}
legend{float:left;margin-right:14px;color:var(--muted)}label{margin-right:16px}
.columns{display:grid;grid-template-columns:290px minmax(0,1fr)}
nav{position:sticky;top:0;height:100vh;overflow:auto;padding:12px 16px 32px;border-right:1px solid var(--line)}
nav h2{font-size:13px;margin:16px 0 4px}nav h2 span{color:var(--muted);font-weight:400}
nav ul{list-style:none;margin:0;padding:0}a{color:inherit}
nav li a{display:block;padding:5px 8px;border-radius:5px;text-decoration:none;overflow-wrap:anywhere}
nav li a:hover{background:var(--soft)}nav small{display:block;color:var(--muted);font-size:12px;line-height:1.35}
main{padding:0 24px 40px}section{padding:24px 0;border-bottom:1px solid var(--line);scroll-margin-top:0}
section h2{font-size:18px;margin:0;overflow-wrap:anywhere}section>.muted{margin:0 0 12px;overflow-wrap:anywhere}
h3{font-size:14px;margin:16px 0 6px}.description{white-space:pre-line;max-width:80ch}
.badge{font-size:12px;font-weight:600;padding:2px 8px;border-radius:4px;vertical-align:2px;white-space:nowrap;
background:light-dark(#e6e9ed,#30363e)}
.badge.changed{background:light-dark(#fdeac0,#574312)}.badge.added{background:light-dark(#d2f0da,#1b4a2a)}
.badge.deleted{background:light-dark(#fadbd8,#5b2320)}.badge.error{background:light-dark(#e7dcf7,#44305f)}
details{margin:10px 0;border:1px solid var(--line);border-radius:6px}
summary{padding:8px 12px;cursor:pointer;background:var(--soft);border-radius:6px;overflow-wrap:anywhere}
details>:not(summary){margin:12px}details b{margin-right:6px}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
figure{margin:0;min-width:0}figcaption{font-size:13px;font-weight:600;color:var(--muted);margin-bottom:4px}
.scroll{overflow:auto;border:1px solid var(--line);background:#fff;width:fit-content;max-width:100%}
img{display:block;max-width:100%;height:auto}
body:has(#full:checked) .pair{grid-template-columns:minmax(0,1fr)}body:has(#full:checked) img{max-width:none}
pre{overflow:auto;font:12px/1.5 ui-monospace,Consolas,monospace}
pre>*{display:block;text-decoration:none;white-space:pre;min-height:1.5em}
ins{background:light-dark(#dcf5e2,#173d23)}del{background:light-dark(#fbe3e1,#4a1f1c)}
footer{padding-top:20px;font-size:13px}
@media(max-width:800px){.columns{display:block}nav{position:static;height:auto;max-height:45vh;border-right:0;
border-bottom:1px solid var(--line)}.pair{grid-template-columns:minmax(0,1fr)}main{padding:0 14px 32px}}
@media print{nav,fieldset{display:none}.columns{display:block}}
"""
