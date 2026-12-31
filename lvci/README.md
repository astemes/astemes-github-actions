# lvci

Runs LabVIEW tests, builds and packages through LabVIEWCLI, with a time limit and a checked result.
It is a Windows PowerShell 5.1 script, so there is nothing to install besides LabVIEW and LabVIEWCLI.

```powershell
.\lvci\lvci.ps1 test  -Path tests
.\lvci\lvci.ps1 build -Path source\My.lvproj -BuildSpec Package -Version 1.2.3 -ArtifactType nipkg -RequireArtifact
.\lvci\lvci.ps1 vip   -Path source\My.vipb -LabVIEWVersion 20.0 -Version 1.2.3
.\lvci\lvci.ps1 run   -Operation MassCompile -OperationArguments '-DirectoryToCompile', 'C:\source'
.\lvci\lvci.ps1 close
```

Relative paths start at the workspace in GitHub Actions, and at the current folder elsewhere.
Run `Get-Help .\lvci\lvci.ps1 -Full` for all options.

## Time limits

| Command | Default limit |
|---|---|
| `build`, `run` | 120 min |
| `test`, `vip` | 60 min |
| `close` | 2 min |

Change it with `-TimeoutMinutes`, or for a whole machine with the environment variable `LVCI_TIMEOUT_MINUTES`.
At the limit, lvci stops LabVIEWCLI and LabVIEW, prints the title of each window it closes and the whole log file, and exits with 124.
For `test`, a LUnit CLI that logs each finished test then shows how far the run got. Older versions work the same but log no tests.
`vip` also stops VI Package Manager.
In CI it stops the LabVIEW at `LabVIEWPath` whoever started it. Outside CI it leaves programs that were already open.

## When LabVIEW crashes during tests

LabVIEW can crash while it loads and compiles many test classes at once, mostly with an empty compile cache.
`test` then runs the test classes one at a time and joins their reports into one, within the same time limit. It shows a warning when it does this.
A class in which LabVIEW crashes again gets one more try with a new LabVIEW. If that crashes too, `test` fails and names the class.
Nothing changes for tests that finish. Failed tests are never repeated.

It counts as a crash when LabVIEW has written an error report to `LabVIEW Data\LVInternalReports` in the documents folder and then:

- LabVIEWCLI fails without a test report, or
- LabVIEW stays open but does not use the processor for 60 seconds.

Test classes are the classes in the project, without its dependencies, or in the folder, that have a method named `Test...`, or that inherit from `Test Case.lvclass` or from another test class there.

## When it fails

- LabVIEWCLI fails. lvci exits with the same code.
- `test` writes no readable report. Failed tests alone do not make it fail, because the test reporter handles those.
- `vip` reports no package, or `build -RequireArtifact` reports no file of the type `-ArtifactType`.
- A built file is reported but does not exist.

`-SuccessExitCodes 0, 3` accepts other exit codes from LabVIEWCLI with `run`, and still passes them on.
`-WarnOnly` turns any failure into a warning.

## Result file

Each run saves its log and a JSON file in `%RUNNER_TEMP%\lvci`, or in `-LogDirectory`.
The JSON holds the outcome, exit code, duration, built file, test counts and error.
In GitHub Actions the step outputs `artifact-path` and `result-path` are set too.

## Environment variables

| Variable | Use |
|---|---|
| `LabVIEWPath`, `LabVIEWPort` | LabVIEW version and VI Server port, as for the actions in this repository |
| `LVCI_TIMEOUT_MINUTES` | Time limit for every command |
| `LVCI_LABVIEWCLI` | Path to LabVIEWCLI when it is not on `PATH` |

`-Headless` is passed to LabVIEWCLI from LabVIEW 2026 on, the first version that supports it. `-Headless always` or `never` overrides that.

## Tests

The tests replace LabVIEWCLI with a stand-in, so they need Python and Pester 5 but no LabVIEW:

```powershell
Invoke-Pester lvci/tests
```
