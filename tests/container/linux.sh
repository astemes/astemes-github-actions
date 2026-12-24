#!/bin/bash
# Same checks as the Windows scripts, in the Linux container.
mkdir -p /ws/out
LV=/usr/local/natinst/LabVIEW-2026-64
cli() { local label=$1; shift; echo "--- $label"; local s=$(date +%s)
  timeout 600 LabVIEWCLI "$@" -LabVIEWPath "$LV/labview" -LogToConsole TRUE -Headless; local c=$?
  echo "TIMING $label $(( $(date +%s)-s )) s, exit code $c"; }
s=$(date +%s)
(apt-get update -qq && apt-get install -y -qq curl unzip) 2>&1 | tail -1
curl -fsSLo /tmp/lunit.vip https://github.com/astemes/astemes-lunit/releases/download/v2.1.2/astemes_lib_lunit-2.1.2.6.vip
# A .vip is a zip file; "File Group 0" of both packages goes into the LabVIEW folder.
for v in /tmp/lunit.vip /ws/lunit-cli/.github/linux-test/*.vip; do
  d=$(mktemp -d); unzip -q "$v" -d "$d"; cp -r "$d/File Group 0/." "$LV/"
done
cp -r "$LV/vi.lib/Astemes/LUnit CLI/LUnitCLI" /usr/local/natinst/nilvcli/Operations/
echo "TIMING unpack LUnit and LUnit CLI $(( $(date +%s)-s )) s"
cli "lunit sandbox" -OperationName LUnit -ProjectPath /ws/sandbox/source/project.lvproj -TestRunners 1 -ReportPath /ws/out/sandbox.xml -ClearIndex TRUE
cli "lunit own tests" -OperationName LUnit -ProjectPath /ws/lunit/tests -TestRunners 1 -ReportPath /ws/out/lunit.xml -ClearIndex TRUE
cli "lunit own tests, 4 runners" -OperationName LUnit -ProjectPath /ws/lunit/tests -TestRunners 4 -ReportPath /ws/out/lunit4.xml -ClearIndex TRUE
cli "build app" -OperationName ExecuteBuildSpec -ProjectPath /ws/sandbox/source/project.lvproj -TargetName "My Computer" -BuildSpecName Application
ls -la /ws/out; exit 0
