# runner-vm

Builds one isolated Windows CI machine per customer on a Hyper-V host, with that customer's tools and GitHub runners.
Each customer has a private repo named `<customer>-ci-runner` that describes the machine. `template/` is the starting point for a new one.

## First trial, without GitHub or LabVIEW

You need a Windows computer with Hyper-V, about 60 GB of free disk and 8 GB of free memory, and a Windows 11 ISO.
[Microsoft's Enterprise evaluation](https://www.microsoft.com/en-us/evalcenter/download-windows-11-enterprise) works for 90 days.

On Windows 11 Pro, turn on both Hyper-V features and restart. The first command does not always include the second:

```powershell
Enable-WindowsOptionalFeature -Online -All -NoRestart -FeatureName Microsoft-Hyper-V
Enable-WindowsOptionalFeature -Online -NoRestart -FeatureName Microsoft-Hyper-V-Management-PowerShell
```

Then, in PowerShell as administrator, in this folder:

```powershell
Set-ExecutionPolicy Bypass -Scope Process
.\ci-vm.ps1 init
.\ci-vm.ps1 base -Iso C:\iso\windows11.iso
Copy-Item .\template C:\git\astemes-ci-runner -Recurse
.\ci-vm.ps1 rebuild -Path C:\git\astemes-ci-runner
.\ci-vm.ps1 status
```

If the ISO holds several editions, `base` lists them, and you pick one with `-Edition`.
Everything is stored in `C:\AstemesCI`. Use `-Root` or the environment variable `CIVM_ROOT` for another disk.

Then add the rest in `runner.yml`, and run `rebuild` after each change:

1. **LabVIEW:** fill in `labview` and `ni`, and set `acceptEulas`.
2. **VIP packages:** add `lvpm.toml` and `lvpm.lock`.
3. **GitHub:** list the customer's repos under `repos`, and store a token with `.\ci-vm.ps1 token`. Use a fine-grained token for those repos with the permission "Administration: read and write". It stays on the host. A machine only gets registration tokens, which expire after an hour.

The template's "Machine trial" workflow shows that jobs reach the machine.

## Commands

| Command | What it does |
|---|---|
| `init` | Creates the folders and the internal network `ci-nat` |
| `base -Iso <file>` | Builds the shared Windows disk. Repeat it for a newer Windows or another edition |
| `rebuild -Path <repo>` | Builds the machine from the customer's repo, checks it, then lets it take over |
| `reset -Customer <name>` | Gives the machine a fresh working disk. `all` resets every machine |
| `schedule -At 03:00` | Resets every machine each night |
| `status` | Lists the machines |
| `key -Customer <name>` | Stores a Windows product key, used from the next rebuild on |
| `remove -Customer <name>` | Deletes a machine, its disks and its runners, after asking |

`reset` and `rebuild` wait up to two hours for a running job. If a machine hangs, `reset -Force` switches it off.

## How it works

A machine starts from three disks on top of each other:

- **base:** Windows from the ISO. Shared by all customers and never changed.
- **layer:** what `runner.yml`, `setup/` and lvpm install. A rebuild makes a new one.
- **work:** what jobs write. A reset replaces it.

The Hyper-V machine is created once, with a fixed network address and TPM. Only its disks change.

In the automated trial on GitHub, without NI software, the base disk took 6 minutes, a build 6.5 minutes and a reset 51 seconds.

During a rebuild the machine takes no jobs, because the new disk is built in the same machine.
The old disk is kept until the new one has passed `verify/`. If anything fails, the machine returns to the old disk.
With `-KeepFailed` it stays on the failed disk so you can look at it.

The new runners first get the label `ci-not-ready`, which no workflow uses. They get the real labels when the new disk has started.

## Isolation

- A machine is registered only to the repos in its `runner.yml`. A repo cannot belong to two machines, and public repos are refused unless you allow them.
- A machine can reach the internet, but not the host, the local network or other machines.
- Jobs run as a local administrator inside the machine. The machine is the boundary, not the account.
- One job runs at a time on a machine, also when it serves several repos. Waiting counts towards the job's own time limit.

## Limits

- LabVIEW before 2026 Q1 needs activation, which these scripts do not do. Add it as a script in `setup/`.
- LabVIEW runs in a Windows service without a desktop. Tests that need to show a window may behave differently.
- VIPM is not installed. Machines that build `.vip` files need it as a script in `setup/`.
- The pinned tools in `tools.json` are updated by hand: change the version, the address and the SHA-256.

## Tests

`tests/CiVm.Tests.ps1` runs without Hyper-V. `tests/hyper-v.ps1` builds, resets and rebuilds a real machine from an ISO.
Both run on GitHub for every change to this folder.
