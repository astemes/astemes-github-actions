#!/bin/bash
# Same checks as the Windows scripts, in the Linux container.
mkdir -p /ws/out
LV=/usr/local/natinst/LabVIEW-2026-64
cli() { local label=$1; shift; echo "--- $label"; local s=$(date +%s)
  timeout 600 LabVIEWCLI "$@" -LabVIEWPath "$LV/labview" -LogToConsole TRUE -Headless; local c=$?
  echo "TIMING $label $(( $(date +%s)-s )) s, exit code $c"; }
s=$(date +%s)
(apt-get update -qq && apt-get install -y -qq curl unzip) 2>&1 | tail -1
curl -fsSLo /tmp/lvpm.tgz https://github.com/Flydroid/lvpm/releases/download/v0.5.0/lvpm-x86_64-unknown-linux-gnu.tar.gz
echo "caee383e72fdbdd5a90d6efcad8e4ef0993fa89e2f87e83f8fc654eed3d0493f  /tmp/lvpm.tgz" | sha256sum -c || exit 1
mkdir /tmp/lvpm; tar xzf /tmp/lvpm.tgz -C /tmp/lvpm; PATH="$(dirname "$(find /tmp/lvpm -name lvpm -type f)"):$PATH"
lvpm targets
for p in astemes_lib_lunit astemes_lib_lunit_cli; do
  timeout 600 lvpm --global --yes --labview-version 2026 install --no-project --hooks $p </dev/null 2>&1 | tail -25
done
lvpm --global --labview-version 2026 list
echo "TIMING lvpm $(( $(date +%s)-s )) s"
ls -d "$LV"/vi.lib/Astemes/* /usr/local/natinst/nilvcli/Operations/L*
[ -d /usr/local/natinst/nilvcli/Operations/LUnitCLI ] || cp -r "$LV/vi.lib/Astemes/LUnit CLI/LUnitCLI" /usr/local/natinst/nilvcli/Operations/
cli "lunit sandbox" -OperationName LUnit -ProjectPath /ws/sandbox/source/project.lvproj -TestRunners 1 -ReportPath /ws/out/sandbox.xml -ClearIndex TRUE
cli "lunit own tests, 4 runners" -OperationName LUnit -ProjectPath /ws/lunit/tests -TestRunners 4 -ReportPath /ws/out/lunit4.xml -ClearIndex TRUE
find /ws/lunit/tests -iname '*Compare*Assert*'
cli "mass compile tests" -OperationName MassCompile -DirectoryToCompile "$(dirname "$(find /ws/lunit/tests -iname 'Test Compare Equal NaNs.vi' | head -1)")"
cli "build app" -OperationName ExecuteBuildSpec -ProjectPath /ws/sandbox/source/project.lvproj -TargetName "My Computer" -BuildSpecName Application
ls -la /ws/out; exit 0
