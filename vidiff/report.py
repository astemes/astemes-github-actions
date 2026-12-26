"""Reads what LabVIEW writes about a VI, and renders the HTML report and its Markdown summary."""
import html
import pathlib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

import pictures

PROJECT_TYPES = {".lvproj", ".lvclass", ".lvlib", ".xctl"}
AREAS = (("Block diagram", "bdChanges", "bd"), ("Front panel", "fpChanges", "fp"))
# What LabVIEW calls a functional change, but does not change what the VI does.
APPEARANCE = {"description", "tip strip", "color", "foreground color", "background color", "text color",
              "text justification", "font name", "font style", "font size", "skip this control when tabbing",
              "data selection", "dropping allowed", "show/hide", "auto grow enable/disable", "visible case"}
# These come with a structure or a wire that is listed or marked itself.
EDGES = {"Tunnel", "Loop Tunnel", "Shift Register", "Case Selector", "Loop Iteration", "Loop Count"}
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


def read_comparison(path):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|&#(?:[0-8]|1[124-9]|2\d|3[01]);", "", read_text(path))
    root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text))
    compared = root.find("./detailInfo/comparedVIs")
    if compared is None:
        raise ValueError("LabVIEW wrote a report without a comparison")
    folder, areas, minor = path.parent, [], []
    for name, tag, overview in AREAS:
        objects, wiring, appearance = {}, False, {}
        for change in compared.findall(f"{tag}/funcChanges"):
            kind = (change.get("diffType") or "change").strip()
            if kind == "wiring changes":
                wiring = True
            elif kind in APPEARANCE or (tag == "fpChanges" and not change.get("objType")):
                appearance.setdefault(kind, []).append(object_name(change))
            elif change.get("objType") in EDGES and kind in ("added", "deleted"):
                wiring = True
            else:
                # LabVIEW lists one object several times, once for each thing that changed.
                objects.setdefault(object_key(change), []).append(change)
        moved = 0
        for change in compared.findall(f"{tag}/cosmChanges"):
            kind = (change.get("diffType") or "").strip()
            if kind in ("moved", "resized", "moved/resized"):
                moved += 1
            elif not kind.startswith("front/back order"):
                appearance.setdefault(kind, []).append(object_name(change))
        whole = [read_picture(folder, f"comparison_files/{overview}_{side}.png") for side in (1, 2)]
        if objects or wiring:
            pairs, numbers = pictures.combine(whole, [
                [read_picture(folder, changes[0].get(f"imagePath{side}")) for side in (1, 2)]
                for changes in objects.values()])
            if not pairs:
                pairs = [pictures.pair(whole)]
            areas.append({"name": name, "wiring": wiring, "pairs": pairs,
                          "changes": [describe(changes, number) for changes, number in zip(objects.values(), numbers)]})
        if appearance or moved:
            minor.append({"name": name, "appearance": appearance, "moved": moved,
                          "pair": None if objects or wiring else pictures.pair(whole)})
    properties = [change.get("diffType") or change.get("attrType") or "changed"
                  for change in compared.findall("attrChanges/attrChange")]
    # The icon is only another picture. Everything else in the VI properties can matter.
    icon = [text for text in properties if text.lower() == "vi icon"]
    return {"areas": areas, "minor": minor, "icon": bool(icon),
            "properties": [text for text in properties if text.lower() != "vi icon"]}


def read_picture(folder, name):
    path = (folder / name).resolve() if name else None
    if path and path.is_relative_to(folder.resolve()) and path.is_file():
        return pictures.load(path)
    return None


def object_key(change):
    # The names of the pictures end with the ids of the object before and after.
    found = re.search(r"_(\d+)_(\d+)_[12]\.png$", change.get("imagePath1") or change.get("imagePath2") or "")
    return found.groups() if found else id(change)


def object_name(change):
    label, kind = change.get("objLabel") or "", change.get("objType") or ""
    if kind == "SubVI":
        label = label.split(":")[-1]
    return label or kind


def describe(changes, number):
    """One line for one object: what happened, to what, and the details."""
    first = changes[0]
    kinds = [(change.get("diffType") or "change").strip() for change in changes]
    action = kinds[0] if kinds[0] in ("added", "deleted") else "changed"
    details = []
    for change, kind in zip(changes, kinds):
        if action != "changed" or (kind == "data type name" and len(changes) > 1):
            continue  # the position of a new object is on the picture
        found = re.fullmatch(r'changed from "(.*)" to "(.*)"', (change.get("detailDesc") or "").strip(), re.S)
        old_new = f"{shorten(found.group(1))} → {shorten(found.group(2))}" if found else shorten(change.get("detailDesc") or "")
        details.append(kind if old_new in ("", "changed") else old_new if kind == "data value" else f"{kind} {old_new}")
    return {"number": number, "action": action, "name": object_name(first),
            "type": first.get("objType") if object_name(first) != first.get("objType") else "",
            "details": ", ".join(details)}


def shorten(text, limit=120):
    text = re.sub(r"\s+", " ", re.sub(r"</?[A-Za-z]+>", "", text)).strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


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
    """One of error, changed, added, deleted, minor, same."""
    result = file["result"]
    if "error" in result:
        return "error"
    if file["status"] in ("added", "deleted"):
        return file["status"]
    if result["areas"] or result["properties"]:
        return "changed"
    return "minor" if result["minor"] or result["icon"] else "same"


ORDER = ("changed", "added", "deleted", "error", "minor", "same")
LABELS = {"changed": "Changed", "added": "New", "deleted": "Deleted", "error": "Not compared",
          "minor": "Appearance only", "same": "No difference"}


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def names(changes, limit=4):
    """Lists objects once each: "Build Path, 3 × Invoke Node"."""
    counts = {}
    for change in changes:
        name = change["name"] or "object"
        counts[name] = counts.get(name, 0) + 1
    texts = [name if count == 1 else f"{count} × {name}" for name, count in counts.items()]
    if len(texts) > limit + 1:
        texts = texts[:limit] + [f"{len(texts) - limit} more"]
    return ", ".join(texts)


def note(file):
    """What happened to a VI in one line."""
    kind, result, parts = outcome(file), file["result"], []
    if kind == "error":
        parts = [result["error"]]
    elif kind == "changed":
        changes = [change for area in result["areas"] for change in area["changes"]]
        for action in ("added", "deleted", "changed"):
            found = [change for change in changes if change["action"] == action]
            if found:
                parts.append(f"{action}: {names(found)}")
        if not changes and result["areas"]:
            parts.append("wiring only, no node added, deleted or changed")
        parts += result["properties"]
    elif kind == "minor":
        parts = minor_lines(result)
    elif "prints" in result:
        # The first sentence of the description, as it says what a new VI is for.
        parts = [shorten(re.split(r"(?<=[.!?])\s|\n", result["description"])[0])] if result["description"] else []
    if file["status"] == "renamed":
        parts.append(f"renamed from {file['old_path']}")
    return "; ".join(parts)


def minor_lines(result):
    lines = []
    for area in result["minor"]:
        parts = [plural(area["moved"], "object") + " moved or resized"] if area["moved"] else []
        for kind, objects in area["appearance"].items():
            known = list(dict.fromkeys(name for name in objects if name))
            parts.append(f"{kind} of {', '.join(known)}" if known else kind)
        lines.append(f"{area['name'].lower()}: {', '.join(parts)}")
    return lines + (["new icon"] if result["icon"] else [])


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
        self.parts, self.embedded, self.pictures = [], 0, 0

    def add(self, text):
        self.parts.append(text)

    def fits(self, data):
        self.embedded += len(data)
        return self.embedded <= MAX_EMBEDDED

    def frame(self, content, label):
        """A picture that a click shows in full size. Works without a script."""
        return (f'<label class="picture" title="Click for full size"><input type="checkbox" '
                f'aria-label="{esc(label)} in full size"><span>{content}</span></label>')

    def image(self, data, label):
        if not self.fits(data):
            return '<p class="muted">Picture left out, the report would get too large</p>'
        return self.frame(f'<img alt="{esc(label)}" src="data:image/png;base64,{data}">', label)

    def marked(self, shown, label):
        """Returns the part to show, and the whole picture, which uses the same data again."""
        if not self.fits(shown["data"]):
            return '<p class="muted">Picture left out, the report would get too large</p>', ""
        self.pictures += 1
        name, width, height = f"picture{self.pictures}", shown["width"], shown["height"]
        parts = [f'<g id="{name}"><image width="{width}" height="{height}" href="data:image/png;base64,{shown["data"]}"/>']
        for number, kind, (left, top, right, bottom) in shown["marks"]:
            parts.append(f'<rect class="{kind}" x="{left}" y="{top}" width="{right - left}" height="{bottom - top}" rx="4"/>')
        for number, kind, (left, top, *_) in shown["marks"]:  # last, so that no frame covers a number
            x, y = max(left, 13), max(top, 13)
            parts.append(f'<g class="{kind}"><circle cx="{x}" cy="{y}" r="12"/><text x="{x}" y="{y + 5}">{number}</text></g>')
        return (self.frame(svg("".join(parts) + "</g>", shown["part"], label), label),
                self.frame(svg(f'<use href="#{name}"/>', (0, 0, width, height), f"Whole {label}"), f"Whole {label}"))

    def pair(self, pair):
        parts, wholes = [], []
        for label, shown in zip(("Before", "After"), pair["pictures"]):
            if shown:
                part, whole = self.marked(shown, label)
                parts.append(f"<figure><figcaption>{label}</figcaption>{part}</figure>")
                wholes.append(f"<figure><figcaption>{label}</figcaption>{whole}</figure>")
        self.add(f'<div class="pair">{"".join(parts)}</div>')
        if pair["cut"]:
            self.add(f'<details><summary>Whole diagram</summary><div class="pair">{"".join(wholes)}</div></details>')


def svg(content, box, label):
    left, top, right, bottom = box
    return (f'<svg role="img" aria-label="{esc(label)}" viewBox="{left} {top} {right - left} {bottom - top}" '
            f'width="{right - left}" height="{bottom - top}">{content}</svg>')


def render(files, info):
    vis, others = split(files)
    page = Page()
    title = f"{info['repository']}: VI changes"
    page.add(f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
             f'<meta name="viewport" content="width=device-width, initial-scale=1">'
             f"<title>{esc(title)}</title><style>{STYLE}</style></head><body>")
    page.add(f"<header><h1>{esc(info['title'] or info['repository'])}</h1>"
             f"<p class=\"muted\">{esc(info['repository'])}, {info['head'][:9]} compared with {info['base'][:9]}</p></header>")
    page.add('<table class="contents">')
    seen = [file["path"].rpartition("/")[2] for file in vis]
    for index, file in enumerate(vis):
        kind = outcome(file)
        folder, _, name = file["path"].rpartition("/")
        link = esc(name) if kind == "same" else f'<a href="#vi{index}">{esc(name)}</a>'
        if seen.count(name) > 1:
            link += f'<br><small>{esc(folder)}</small>'
        page.add(f'<tr><td><span class="badge {kind}">{LABELS[kind]}</span></td><td>{link}</td><td>{esc(note(file))}</td></tr>')
    if others:
        page.add(f'<tr><td></td><td><a href="#others">{plural(len(others), "other file")}</a></td><td></td></tr>')
    page.add("</table><main>")
    for index, file in enumerate(vis):
        if outcome(file) != "same":
            render_vi(page, index, file)
    if others:
        render_others(page, others, info)
    page.add(f"</main><footer>Made with {esc(info['image'])}. A question mark in a diagram is a VI that is not in the "
             "repository, for example from a driver or a package.</footer></body></html>\n")
    return "\n".join(page.parts)


def render_vi(page, index, file):
    kind, result = outcome(file), file["result"]
    folder, _, name = file["path"].rpartition("/")
    page.add(f'<section id="vi{index}"><h2>{esc(name)} <span class="badge {kind}">{LABELS[kind]}</span></h2>'
             f'<p class="muted">{esc(folder)}</p>')
    if file["status"] == "renamed":
        page.add(f"<p>Renamed from {esc(file['old_path'])}</p>")
    if kind == "error":
        page.add(f"<p>{esc(result['error'])}</p>")
    elif "prints" in result:
        render_print(page, result)
    else:
        for area in result["areas"]:
            render_area(page, area)
        if result["properties"]:
            page.add(f"<p>VI properties: {esc(', '.join(result['properties']))}</p>")
        render_minor(page, result, kind == "minor")
    page.add("</section>")


def render_area(page, area):
    page.add(f"<h3>{area['name']}</h3>")
    if area["changes"]:
        page.add('<ul class="changes">')
        changes = sorted(area["changes"], key=lambda change: change["number"] or 10_000)
        for action in ("added", "deleted"):
            found = [show_change(change) for change in changes if change["action"] == action]
            if found:
                page.add(f"<li>{action.capitalize()} {' '.join(found)}</li>")
        for change in changes:
            if change["action"] == "changed":
                page.add(f"<li>Changed {show_change(change)}</li>")
        if area["wiring"]:
            page.add("<li>Wiring changed</li>")
        page.add("</ul>")
    else:
        page.add("<p>Only the wiring changed. No node was added, deleted or changed. LabVIEW does not say which wires.</p>")
    for index, pair in enumerate(area["pairs"]):
        if index:
            page.add("<h4>In another case of the same diagram</h4>")
        page.pair(pair)


def show_change(change):
    mark = f'<b class="mark {change["action"]}">{change["number"]}</b>' if change["number"] else ""
    kind = f' <span class="muted">{esc(change["type"])}</span>' if change["type"] and change["type"] != "SubVI" else ""
    details = f": {esc(change['details'])}" if change["details"] else ""
    return f'<span class="change">{mark}<strong>{esc(change["name"])}</strong>{kind}{details}</span>'


def render_minor(page, result, is_all):
    lines = minor_lines(result)
    if not lines:
        return
    page.add(f"<details{' open' if is_all else ''}><summary>Appearance and layout</summary><ul>")
    page.add("".join(f"<li>{esc(line[:1].upper() + line[1:])}</li>" for line in lines) + "</ul>")
    for area in result["minor"]:
        # A tidied diagram needs no picture. A changed front panel is what the user sees.
        if area["pair"] and area["name"] == "Front panel":
            page.pair(area["pair"])
    page.add("</details>")


def render_print(page, result):
    if result["description"]:
        page.add(f'<p class="description">{esc(result["description"])}</p>')
    prints = result["prints"]
    diagrams, panels = prints.get("Block Diagram", []), prints.get("Front Panel", [])
    for image in diagrams[:1] or panels[:1]:
        page.add(page.image(image, "Block diagram" if diagrams else "Front panel"))
    if len(diagrams) > 1:
        page.add(f"<details><summary>{plural(len(diagrams) - 1, 'hidden case')}</summary>")
        page.add("".join(page.image(image, "Hidden case") for image in diagrams[1:]) + "</details>")
    if diagrams and panels:
        page.add(f"<details><summary>Front panel</summary>{page.image(panels[0], 'Front panel')}</details>")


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
--text:light-dark(#1d2329,#e4e8ec);--muted:light-dark(#5b6570,#98a2ad);--page:light-dark(#fff,#12161b);
--added:#0a7d2c;--deleted:#c21f1f;--changed:#5a2fd0}
*{box-sizing:border-box}body{margin:0 auto;max-width:2000px;padding:20px 28px 40px;font:15px/1.5 system-ui,sans-serif;
color:var(--text);background:var(--page)}
h1{font-size:22px;line-height:1.3;margin:0}header p{margin:4px 0 16px}.muted,footer,small{color:var(--muted)}
a{color:light-dark(#0b62c4,#6cb0ff)}
.contents{border-collapse:collapse}.contents td{padding:5px 20px 5px 0;vertical-align:top;overflow-wrap:anywhere}
.contents td:nth-child(2){min-width:200px}.contents td:first-child{white-space:nowrap}
section{margin-top:28px;padding-top:24px;border-top:1px solid var(--line)}
section h2{font-size:19px;margin:0;overflow-wrap:anywhere}h2+.muted{margin:0 0 8px;overflow-wrap:anywhere}
h3{font-size:15px;margin:18px 0 4px}h4{font-size:14px;margin:20px 0 0}
.description{white-space:pre-line;max-width:80ch}
.badge{display:inline-block;font-size:12px;font-weight:600;padding:2px 8px;border-radius:4px;vertical-align:2px;white-space:nowrap;
background:light-dark(#e6e9ed,#30363e)}
.badge.changed{background:light-dark(#e6defb,#3c2c70)}.badge.added{background:light-dark(#d2f0da,#1b4a2a)}
.badge.deleted{background:light-dark(#fadbd8,#5b2320)}.badge.error{background:light-dark(#fdeac0,#574312)}
.changes{list-style:none;padding:0;margin:6px 0 12px}.changes li{margin:4px 0;overflow-wrap:anywhere}
.change{display:inline-block;margin:2px 14px 2px 4px}
.mark{display:inline-block;min-width:22px;height:22px;margin-right:4px;padding:0 5px;border-radius:11px;color:#fff;
font-size:12px;line-height:22px;text-align:center}
.mark.added{background:var(--added)}.mark.deleted{background:var(--deleted)}.mark.changed{background:var(--changed)}
.pair{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start}figure{margin:0;max-width:100%}
figcaption{font-size:13px;font-weight:600;margin:8px 0 4px}figcaption small{font-size:13px;font-weight:400}
.picture{display:block;max-width:100%;cursor:zoom-in}.picture input{position:absolute;opacity:0}
.picture span{display:block;width:fit-content;max-width:100%;overflow:auto;border:1px solid var(--line);background:#fff}
.picture input:focus-visible+span{outline:2px solid #2f7fe0}
.picture img,.picture svg{display:block;max-width:100%;height:auto}
.picture:has(:checked){cursor:zoom-out}.picture:has(:checked) img,.picture:has(:checked) svg{max-width:none}
rect{fill:none;stroke-width:3}rect.added{stroke:var(--added)}rect.deleted{stroke:var(--deleted)}rect.changed{stroke:var(--changed)}
g.added{fill:var(--added)}g.deleted{fill:var(--deleted)}g.changed{fill:var(--changed)}
circle{stroke:#fff;stroke-width:1.5}text{fill:#fff;font:700 14px system-ui,sans-serif;text-anchor:middle}
details{margin:14px 0 0}summary{cursor:pointer;color:var(--muted)}details ul{margin:6px 0;overflow-wrap:anywhere}
pre{overflow:auto;padding:10px;background:var(--soft);font:12px/1.5 ui-monospace,Consolas,monospace}
pre>*{display:block;text-decoration:none;white-space:pre;min-height:1.5em}
ins{background:light-dark(#dcf5e2,#173d23)}del{background:light-dark(#fbe3e1,#4a1f1c)}
footer{margin-top:36px;font-size:13px}
@media(max-width:800px){body{padding:14px}.contents tr{display:block;margin-bottom:10px}.contents td{display:inline-block;padding:1px 8px 1px 0}}
"""
