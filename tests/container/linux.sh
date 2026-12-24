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
cli "mass compile" -OperationName MassCompile -DirectoryToCompile /ws/lunit/astemes-string-diff-utils/source
cli "vi analyzer" -OperationName RunVIAnalyzer -ConfigPath /ws/lunit/astemes-string-diff-utils/source -ReportPath /ws/out/via.html -ReportSaveType HTML
cli "vi diff" -OperationName CreateComparisonReport -VI1 "/ws/lunit/astemes-string-diff-utils/source/Find Index to Insert at.vi" -VI2 "/ws/lunit/astemes-string-diff-utils/source/Find Common Chars.vi" -ReportType HTMLSingleFile -ReportPath /ws/out/diff.html
cli "build app" -OperationName ExecuteBuildSpec -ProjectPath /ws/sandbox/source/project.lvproj -TargetName "My Computer" -BuildSpecName Application
cli "build lunit" -OperationName ExecuteBuildSpec -ProjectPath "/ws/lunit/source/LUnit Framework.lvproj" -TargetName "My Computer" -BuildSpecName LUnit
for f in /ws/out/*.xml; do echo "$f tests=$(grep -c '<testcase' "$f") failures=$(grep -c '<failure' "$f") errors=$(grep -c '<error' "$f")"; head -c 600 "$f"; echo; done
ls -la /ws/out; exit 0
