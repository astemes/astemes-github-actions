# CI machine

This repo describes one customer's CI machine. The scripts that build it are in
[astemes-github-actions/runner-vm](https://github.com/astemes/astemes-github-actions/tree/main/runner-vm).

| Path | Content |
|---|---|
| `runner.yml` | LabVIEW versions, NI packages, repos, labels and machine size |
| `lvpm.toml`, `lvpm.lock` | VIP packages installed into LabVIEW. Optional. Write the lock with `lvpm lock` |
| `setup/*.ps1` | Extra installation steps, run in name order as administrator. A script that outputs `restart` is run again after Windows has restarted |
| `verify/*.ps1` | Checks the new machine must pass before it replaces the old one. A script fails by throwing or by its exit code |
| `inventory/nipkg.txt` | The NI packages on the machine, written by `rebuild`. Commit it for the weekly dependency check |
| `tools/` | Customer-specific tools. The whole repo is at `C:\ci\repo` on the machine |

Keep passwords, serial numbers and product keys out of this repo.
