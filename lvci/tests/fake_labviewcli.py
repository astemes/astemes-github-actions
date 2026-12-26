#!/usr/bin/env python3
"""Stands in for LabVIEWCLI in the lvci tests. FAKE_MODE chooses how it behaves."""
import json
import os
import subprocess
import sys
import time

arguments = sys.argv[1:]
with open(os.environ["FAKE_ARGS"], "w", encoding="utf-8") as f:
    json.dump(arguments, f)


def value(name):
    return arguments[arguments.index(name) + 1]


mode = os.environ.get("FAKE_MODE", "ok")
artifact = os.environ.get("FAKE_ARTIFACT", "")
log = value("-LogFilePath")
with open(log, "w") as f:
    f.write("fake log line\n")
    if mode in ("hang", "fail"):
        f.writelines(f"test {i} done\n" for i in range(1, 101))
print("LabVIEWCLI started logging in file: ", log, flush=True)

if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.environ["FAKE_ARGS"] + ".pid", "w") as f:
        f.write(str(child.pid))
    time.sleep(60)
if mode == "linger":
    # Like LabVIEW, a child that outlives the CLI and keeps its output open.
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
if mode == "fail":
    print("An error occurred", file=sys.stderr)
    sys.exit(3)

print("\nOperation output: ")
if mode == "tests":
    with open(value("-ReportPath"), "w") as f:
        f.write(
            '<testsuites><testsuite name="s"><testcase name="a"/>'
            '<testcase name="b"><failure message="x"/></testcase>'
            '<testcase name="c"><skipped/></testcase></testsuite></testsuites>'
        )
if mode == "badreport":
    with open(value("-ReportPath"), "w") as f:
        f.write("<testsuites>")
if artifact:
    print("Generated files are:")
    if mode != "missing":
        open(artifact, "w").close()
    print(artifact)
print(f"\n{value('-OperationName')} operation succeeded.")
