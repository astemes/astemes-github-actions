#!/bin/bash
# Same checks as the Windows scripts, in the Linux container.
mkdir -p /ws/out
LV=/usr/local/natinst/LabVIEW-2026-64
ls /usr/local/natinst "$LV" "$LV/vi.lib/AppBuilder" 2>&1 | head -80
which LabVIEWCLI vipm; dpkg -l | grep -iE 'labview|analyzer|vipm' | awk '{print $2,$3}'
cli() { local label=$1; shift; echo "--- $label"; local s=$(date +%s)
  timeout 600 LabVIEWCLI "$@" -LabVIEWPath "$LV/labview" -LogToConsole TRUE -Headless; local c=$?
  echo "TIMING $label $(( $(date +%s)-s )) s, exit code $c"; }
cli "mass compile cold" -OperationName MassCompile -DirectoryToCompile /ws/lunit/astemes-string-diff-utils
cli "mass compile again" -OperationName MassCompile -DirectoryToCompile /ws/lunit/astemes-string-diff-utils
s=$(date +%s)
apt-get install -y -qq curl >/dev/null 2>&1
curl -fsSLo /tmp/vipm.deb https://packages.jki.net/vipm/preview/vipm_latest_preview_amd64.deb && apt-get install -y -qq /tmp/vipm.deb 2>&1 | tail -3
echo "TIMING vipm download and install $(( $(date +%s)-s )) s"
export VIPM_NONINTERACTIVE=1 VIPM_ASSUME_YES=1 NO_COLOR=1 DISPLAY=:99
Xvfb :99 >/dev/null 2>&1 &
mkdir -p /tmp/natinst; touch /tmp/natinst/LVContainer.txt
"$LV/labview" --headless >/tmp/lv.log 2>&1 &
sleep 5; vipm --version; s=$(date +%s)
timeout 300 vipm refresh; timeout 400 vipm install -y astemes_lib_lunit astemes_lib_lunit_cli; echo "TIMING vipm packages $(( $(date +%s)-s )) s, exit code $?"
vipm list --installed; find / -iname '*LUnit*' -maxdepth 9 -not -path '/ws/*' -not -path '/proc/*' 2>/dev/null | grep -v examples | head -20
cli "lunit sandbox" -OperationName LUnit -ProjectPath /ws/sandbox/source/project.lvproj -TestRunners 1 -ReportPath /ws/out/sandbox.xml -ClearIndex TRUE
cli "lunit own tests" -OperationName LUnit -ProjectPath /ws/lunit/tests -TestRunners 1 -ReportPath /ws/out/lunit.xml -ClearIndex TRUE
cli "build app" -OperationName ExecuteBuildSpec -ProjectPath /ws/sandbox/source/project.lvproj -TargetName "My Computer" -BuildSpecName Application
head -4 /ws/out/*.xml; exit 0
