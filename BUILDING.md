# Building Envidia

A release is one standalone executable per system (PyInstaller `--onefile`, no Python needed to run it), each
with a `.sha256` beside it. PyInstaller cannot cross-build, so every file is built natively and started once.
`.forgejo/workflows/release.yml` builds Linux x86-64 on the Beelink and macOS arm64 on the Mac when a `v*` tag is
pushed to Forgejo, and attaches them to the tag's Forgejo release. Linux arm64, macOS Intel and both Windows
files are built on GitHub (`.github/workflows/arm.yml`, `.github/workflows/x86.yml`) once the tag is published
there.

## Release files

| Platform | Architecture | Files | Built on | Job |
|---|---|---|---|---|
| Linux | x86-64 | `envidia-<v>-linux-x86_64`, `envidia-<v>-linux-x86_64.sha256` | Beelink (`docker`, ubuntu:22.04, Python 3.12.15 from python-build-standalone) | `linux` |
| macOS | Arm64 | `envidia-<v>-macos-arm64`, `envidia-<v>-macos-arm64.sha256` | Mac (`macos`, Python 3.12.15 from python-build-standalone) | `macos` |
| Linux | Arm64 | `envidia-<v>-linux-arm64`, `envidia-<v>-linux-arm64.sha256` | GitHub (published release, `ubuntu-22.04-arm`, setup-python 3.12) | `arm.yml` on GitHub |
| Windows | Arm64 | `envidia-<v>-windows-arm64.exe`, `envidia-<v>-windows-arm64.exe.sha256` | GitHub (published release, `windows-11-arm`, setup-python 3.12) | `arm.yml` on GitHub |
| macOS | x86-64 | `envidia-<v>-macos-x86_64`, `envidia-<v>-macos-x86_64.sha256` | GitHub (published release, `macos-15-intel`, setup-python 3.12) | `x86.yml` on GitHub |
| Windows | x86-64 | `envidia-<v>-windows-x86_64.exe`, `envidia-<v>-windows-x86_64.exe.sha256` | GitHub (published release, `windows-2022`, setup-python 3.12) | `x86.yml` on GitHub |

`<v>` is the release's version: the tag without its `v`, which must be the `version` in `pyproject.toml` (now
0.1.0). Each `.sha256` is in `sha256sum` format. There is no combined SHA256SUMS file; each Forgejo job also
attaches `SHA256SUMS-<job>.sig`, its files' hashes signed with Carino's build key.

## Release a version

1. Set `version` in `pyproject.toml`. Every build job fails unless the tag is `v<version>` or
   `v<version>-something`.
2. `git tag vX.Y.Z && git push origin vX.Y.Z` on Forgejo starts the release builds. A hyphen (`vX.Y.Z-rc1`)
   makes a pre-release. `git/ci runs Envidia` shows the runs (git/ci is in carino/beelink). The `macos` job waits
   while the Mac's runner is offline; the Linux file is attached already.
3. Check the Forgejo release, then publish it: Forgejo -> Actions -> **publish** -> Run workflow (branch: main),
   release `vX.Y.Z`. GitHub gets the tag and a release with the Forgejo files. That tag push on GitHub starts
   `arm.yml` and `x86.yml`, which add their four files to the same GitHub release (making it if it is not there
   yet).

Rebuilding a tag's files: release.yml takes the tag through `workflow_dispatch` (input `tag`; the tag must exist
on Forgejo): `git/ci run Envidia release.yml tag=vX.Y.Z`. On GitHub, `arm.yml` and `x86.yml` take the
same `tag` input from Run workflow; a file of the same name is replaced.

Testing builds: release.yml also builds main every night when it has new commits, and whenever it is started
without a tag (`git/ci run Envidia release.yml`). Each is a Forgejo pre-release `testing-<date>.<run>` with the
Linux x86-64 and macOS arm64 files only, version `<newest tag's>+testing.<date>.<run>` (in the file names and in
`envidia --version`, stamped into the job's checkout, never committed); the newest five are kept. They never go
to GitHub.

## Build by hand

Builds for others come from Forgejo's runners (and GitHub, for the four files above) only. These commands are
for testing on your own computer, and build only for the system you are on. Build requirements are pinned with
hashes in `packaging/build-requirements.txt` (PyInstaller 6.22.3). The executable lands in `dist/envidia`
(`dist/envidia.exe` on Windows); the workflows then rename it to `envidia-<v>-<system>` and write its `.sha256`.

### Linux (x86-64)

Python 3.9+ (the releases use 3.12) and binutils (`objdump`):

```bash
# Fedora (on an Atomic desktop, inside a toolbox)
sudo dnf install python3 pipx git-core pciutils binutils
# Debian 12+ / Ubuntu 22.04+
sudo apt install python3 python3-venv pipx git pciutils binutils
```

```bash
python3 -m venv .venv && .venv/bin/pip install --require-hashes --only-binary=:all: -r packaging/build-requirements.txt
.venv/bin/python -m PyInstaller --onefile --name envidia --paths src packaging/entry.py
dist/envidia --version
```

The release file is built in `ubuntu:22.04` (its glibc 2.35 is the floor the file needs) with Python 3.12.15 from
python-build-standalone release 20261009 (`cpython-3.12.15+20261009-x86_64-unknown-linux-gnu-install_only.tar.gz`,
SHA-256 in release.yml). A file built on a newer distribution needs that distribution's glibc or newer.

### Linux (Arm64)

The same commands on an arm64 Linux machine. The release file comes from GitHub's `ubuntu-22.04-arm` (glibc 2.35)
with Python 3.12.

### Windows

Python 3.12, as on GitHub's `windows-2022` and `windows-11-arm`:

```
winget install --id Python.Python.3.12
winget install --id Git.Git
```

In Git Bash, from the repo root (the workflows' commands):

```bash
python -m pip install --disable-pip-version-check -q --require-hashes --only-binary=:all: -r packaging/build-requirements.txt
python -m PyInstaller --onefile --name envidia --paths src packaging/entry.py
dist/envidia.exe --version
```

### macOS

The same commands as for Linux. The release file uses Python 3.12.15 from python-build-standalone
(`cpython-3.12.15+20261009-aarch64-apple-darwin-install_only.tar.gz`), built for macOS 11 and newer. With
Homebrew's Python (`brew install python`) the executable runs only on that macOS version or newer. An Intel file
needs an x86_64 Python (Envidia does not build universal2); the release one comes from GitHub's `macos-15-intel`.

## Notes

- Signing: none, and no secrets. The macOS files are signed ad hoc and not notarised; the Windows `.exe` files are
  not code-signed.
- Each job runs the unit tests, then the built file once (`--version`, then `--no-ledger --stakeout 1 --json`):
  exit 0, 1 or 2 is a verdict, anything else a crash. That proves the file starts and reports, not that it reads
  a card correctly (the runners have no real GPU).
- python-build-standalone is pinned in release.yml's `env:` (`PBS_RELEASE`, `PBS_PYTHON`, `PBS_LINUX_SHA256`,
  `PBS_MACOS_SHA256`): bump all four together.
- `packaging/build-requirements.txt` is generated from `packaging/build-requirements.in` with
  `uv pip compile --universal --generate-hashes --python-version 3.12 packaging/build-requirements.in -o packaging/build-requirements.txt`.
- The release notes come from release.yml's `NOTES` and name all six files; whichever job makes the Forgejo
  release uses them.
- The README's Download section still says to check against `SHA256SUMS-x86_64` and `SHA256SUMS-arm64`: those are
  no longer made; each file has its own `.sha256`.
- Only on GitHub: Linux arm64, macOS Intel and both Windows builds.
