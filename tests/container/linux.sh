#!/bin/bash
# Same checks as the Windows scripts, in the Linux container.
mkdir -p /ws/out
LV=/usr/local/natinst/LabVIEW-2026-64
cli() { local label=$1; shift; echo "--- $label"; local s=$(date +%s)
  timeout 600 LabVIEWCLI "$@" -LabVIEWPath "$LV/labview" -LogToConsole TRUE -Headless; local c=$?
  echo "TIMING $label $(( $(date +%s)-s )) s, exit code $c"; }
s=$(date +%s)
(apt-get update -qq && apt-get install -y -qq curl unzip) 2>&1 | tail -2
curl -fsSLo /tmp/vipm.deb https://packages.jki.net/vipm/preview/vipm_latest_preview_amd64.deb && apt-get install -y -qq /tmp/vipm.deb 2>&1 | tail -3
echo "TIMING vipm download and install $(( $(date +%s)-s )) s"
export VIPM_NONINTERACTIVE=1 VIPM_ASSUME_YES=1 NO_COLOR=1 DISPLAY=:99 LABVIEW_VERSION_YEAR=2026
Xvfb :99 -screen 0 1280x1024x24 >/dev/null 2>&1 &
mkdir -p /tmp/natinst; echo 1 > /tmp/natinst/LVContainer.txt
"$LV/labview" --headless >/tmp/lv.log 2>&1 &
sleep 5
vipm --version
s=$(date +%s); timeout 300 vipm refresh; echo "TIMING vipm refresh $(( $(date +%s)-s )) s"
s=$(date +%s); timeout 600 vipm install -y astemes_lib_lunit astemes_lib_lunit_cli; c=$?; echo "TIMING vipm install $(( $(date +%s)-s )) s, exit code $c"
vipm list --installed
ls -d "$LV"/vi.lib/Astemes/* /usr/local/natinst/nilvcli/Operations/*
find / -ipath '*operations/lunit*' -not -path '/ws/*' -not -path '/proc/*' 2>/dev/null | head
cli "lunit sandbox" -OperationName LUnit -ProjectPath /ws/sandbox/source/project.lvproj -TestRunners 1 -ReportPath /ws/out/sandbox.xml -ClearIndex TRUE
cli "lunit own tests" -OperationName LUnit -ProjectPath /ws/lunit/tests -TestRunners 1 -ReportPath /ws/out/lunit.xml -ClearIndex TRUE
cli "mass compile" -OperationName MassCompile -DirectoryToCompile /ws/lunit/astemes-string-diff-utils/source
cli "vi analyzer" -OperationName RunVIAnalyzer -ConfigPath /ws/lunit/astemes-string-diff-utils/source -ReportPath /ws/out/via.html -ReportSaveType HTML
cli "vi diff" -OperationName CreateComparisonReport -VI1 "/ws/lunit/astemes-string-diff-utils/source/Find Index to Insert at.vi" -VI2 "/ws/lunit/astemes-string-diff-utils/source/Find Common Chars.vi" -ReportType HTMLSingleFile -ReportPath /ws/out/diff.html
cli "build app" -OperationName ExecuteBuildSpec -ProjectPath /ws/sandbox/source/project.lvproj -TargetName "My Computer" -BuildSpecName Application
cli "build lunit" -OperationName ExecuteBuildSpec -ProjectPath "/ws/lunit/source/LUnit Framework.lvproj" -TargetName "My Computer" -BuildSpecName LUnit
s=$(date +%s); VIPM_COMMUNITY_EDITION=1 timeout 300 vipm build /ws/lunit/source/LUnit.vipb; c=$?; echo "TIMING vipm build $(( $(date +%s)-s )) s, exit code $c"
for f in /ws/out/*.xml; do echo "$f tests=$(grep -c '<testcase' "$f") failures=$(grep -c '<failure' "$f") errors=$(grep -c '<error' "$f")"; head -c 600 "$f"; echo; done
ls -la /ws/out; exit 0
