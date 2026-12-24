"""Prints the totals and failures of the JUnit reports given as arguments."""
import sys
import xml.etree.ElementTree as ET

for path in sys.argv[1:]:
    cases = list(ET.parse(path).getroot().iter("testcase"))
    failed = [c for c in cases if len(c)]
    seconds = sum(float(c.get("time") or 0) for c in cases)
    print(f"{path}: {len(cases)} tests, {len(failed)} not passed, {seconds:.0f} s")
    for c in failed:
        text = " ".join(" ".join([*n.attrib.values(), n.text or ""]) for n in c)
        print(f"  {c.get('status')} {c.get('classname')} / {c.get('name')}: {' '.join(text.split())[:260]}")
