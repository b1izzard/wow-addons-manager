# wam: World of Warcraft addon manager

`wam` is a command line tool for Windows (it also runs on Linux and macOS) that
keeps your World of Warcraft addons up to date. It gets addons from:

- **CurseForge**, through the official CurseForge API (needs a free API key)
- **GitHub releases**, for addons whose files link to their GitHub repository

What it does:

1. `wam check`: checks installed addons for new versions
2. `wam update`: updates all outdated addons, or only the ones you choose
3. `wam search`: searches for addons by name or description
4. `wam install`, `wam identify`, `wam link`: install new addons and tell wam where existing ones come from

It uses only the Python standard library, so there is nothing else to install.

## Installation (Windows)

1. Install Python 3.9 or newer from <https://www.python.org/downloads/windows/>
   and tick **"Add python.exe to PATH"** in the installer.
2. Open a terminal (PowerShell or cmd) in this folder and run:

   ```
   py -m pip install .
   ```

   This installs a `wam.exe` command into Python's `Scripts` folder.
3. Open a **new** terminal and run `wam --help`. If you get "wam is not
   recognized", that `Scripts` folder is not on your PATH: see below.

You can always type `py -m wam ...` instead of `wam ...`. That works from any
folder after step 2, and from this folder even without installing.

### If `wam` is not recognized

pip prints a warning naming the folder it put `wam.exe` in, for example:

```
WARNING: The script wam.exe is installed in 'C:\Users\you\AppData\Roaming\Python\Python312\Scripts' which is not on PATH.
```

To see it again, run `py -m pip install --force-reinstall --no-deps .`. The
folder is usually one of these:

- `%APPDATA%\Python\Python3XX\Scripts` (pip uses this when it cannot write to
  Python's own folder, for example when Python is under Program Files)
- `%LOCALAPPDATA%\Programs\Python\Python3XX\Scripts`
- `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.XX_...\LocalCache\local-packages\Python3XX\Scripts`
  (Python from the Microsoft Store)

To add it to PATH, open Start, search for **"Edit environment variables for
your account"**, select **Path** and click **Edit**, then **New**. Paste the
folder and click **OK**. Then open a new terminal, because terminals that were
already open keep the old PATH.

Or use the standalone `wam.exe` below: its build script adds it to PATH for
you.

### Standalone `wam.exe` (no Python needed on the target PC)

On a Windows machine that has Python, run `build_exe.bat`. It uses the `py`
launcher that comes with Python, or `python` if `py` is not installed. The
script installs PyInstaller, builds `dist\wam.exe` and adds the `dist` folder to
your user PATH (no admin rights needed). Open a new terminal afterwards and run
`wam --help`.

- Running it again rebuilds the exe. The PATH entry is not added twice.
- If you move or delete this folder, remove the old `dist` entry from PATH in
  the same "Edit environment variables for your account" window.
- To use `wam.exe` on another PC, copy it there. It runs from any folder. To
  type just `wam`, put it in a folder that is on that PC's PATH.
- If you also installed with pip and both folders are on PATH, the one listed
  first in PATH is used.

## Setup

```
wam config --wow-path "C:\Program Files (x86)\World of Warcraft" --curseforge-key "<your key>"
```

- **WoW path**: wam looks for the game in the Windows registry and common
  folders, so this is often not needed. You can give the WoW root folder, a
  client folder such as `_retail_` or `_classic_era_`, or the `Interface\AddOns`
  folder.
- **Flavor**: retail is the default. To manage another client, use
  `wam config --flavor classic_era` (or `classic`, `anniversary`, `forever`,
  `ptr`, ...), or pass `--flavor` with a single command.
- **CurseForge API key**: sign in at <https://console.curseforge.com/> and create
  an API key. Without a key, wam can only check and install GitHub-hosted addons.
  In PowerShell, put the key in *single* quotes because it usually contains `$`:
  `wam config --curseforge-key '$2a$10$...'`.
- **GitHub token** (optional): GitHub allows 60 API requests per hour without a
  token. If you track many GitHub addons, create a token (no scopes needed) at
  <https://github.com/settings/tokens> and run `wam config --github-token <token>`.

Run `wam config` with no options to see the current settings and the detected
AddOns folder and game version. You can also set secrets as environment
variables: `CURSEFORGE_API_KEY` and `GITHUB_TOKEN`.

## Usage

```
wam list                         installed addons and where they come from
wam check                        which addons have updates (--all also lists current ones)
wam update                       update every outdated addon (asks first; -y skips the question)
wam update details weakauras     update only these (name, folder name or cf:/gh: id)
wam update -i                    pick from a numbered list ("1 3 5-7", "all")
wam update --dry-run             show what would be updated
wam update --force bigwigs       reinstall even if up to date

wam search "damage meter"                     name and description, CurseForge and GitHub
wam search bags --in description              only match descriptions
wam search details --in name -s curseforge    only names, only CurseForge

wam install cf:61284                          CurseForge project ID
wam install details                           CurseForge slug
wam install https://www.curseforge.com/wow/addons/details
wam install gh:BigWigsMods/BigWigs            GitHub releases (or a github.com URL)

wam identify                     look up addons with unknown source on CurseForge
wam link MyAddon gh:me/MyAddon   set an addon's source by hand
wam unlink MyAddon               forget a source set by link/identify/install
```

Example:

```
> wam check
AddOns: C:\Program Files (x86)\World of Warcraft\_retail_\Interface\AddOns  [Retail, stable releases]
Checking 23 addon(s)...
Addon                  Installed   Latest      Source                  Status
Deadly Boss Mods       12.0.10     12.0.12     cf:3358                 update available
WeakAuras              5.19.0      5.19.2      cf:65387                update available?

2 update(s) available. Run 'wam update' to install them.
21 addon(s) up to date (use --all to list them).
```

## How it finds an addon's source

wam reads every folder in `Interface\AddOns` and its `.toc` file. The first
match wins:

1. **Installed or linked by wam**: recorded in `Interface\wam-state.json`
   (CurseForge file ID or GitHub release tag), so update checks are exact.
2. **`## X-Curse-Project-ID:`** in the `.toc`: most addons published on
   CurseForge have it.
3. **A GitHub link in the `.toc`** (`X-Website`, `X-Github`, `X-Repository`,
   ...) or in the addon's README/CHANGELOG. Links in README files only count if
   the repository name matches the folder name.
4. Otherwise the addon has an *unknown source*. `wam identify` searches
   CurseForge and accepts a project only if its latest files contain a folder
   with the same name. `wam link` sets the source by hand.

Folders that ship together, such as `DBM-Core` and `DBM-StatusBarTimers`, or
`ElvUI` and `ElvUI_Options`, are grouped into one addon.

When an addon was not installed by wam, its `## Version:` is compared with the
name of the latest file or release. If they don't clearly match, the status is
`update available?`. Updating once makes wam record the exact file or tag, and
later checks are exact.

If an addon is on both CurseForge and GitHub, CurseForge is used, unless you run
`wam config --prefer github` or have no CurseForge key. If a CurseForge author
blocks downloads through third-party tools, wam uses the GitHub release when it
knows one. Otherwise it prints the page to download the addon from by hand.

### Choosing the right download

- **CurseForge**: the newest file for your client's game version (Retail,
  Classic Era, MoP Classic, ...) in the selected channel
  (`wam config --channel stable|beta|alpha`).
- **GitHub**: the latest release (pre-releases too for beta/alpha). If the
  release has a `release.json` (written by the BigWigs packager, used by most
  GitHub-hosted addons), wam uses it to pick the zip for your client. Otherwise
  it goes by the zip names (`-classic`, `-bcc`, `-wrath`, `-cata`, `-mists`,
  `-forever`, ...).

The game version is read from the client (`.build.info`). WoW Forever
(`_forever_`) is recognized by its folder, because its version number looks like
Classic Era's. You can override it with `wam config --game-version mists` (or
`retail`, `vanilla`, `tbc`, `wrath`, `cata`, `forever`).

## Safety

- Archives are checked before anything is written. Absolute paths and `..`
  are refused, and names that Windows cannot store are skipped.
- An update must contain at least one of the addon's current folders.
  Otherwise nothing is installed, which protects against a wrong GitHub link.
- New folders are unpacked into `Interface\.wam-tmp` first, then swapped in.
  If a step fails, the previous folders are put back.
- With `wam config --keep-backups yes`, old versions are kept in `Interface\.wam-backup`.
- wam never replaces an addon folder that is a symlink or junction (a
  developer checkout).
- Folders that disappear from a newer version of an addon are left in place.

## Files

| What | Where |
| --- | --- |
| Settings | `%APPDATA%\wam\config.json` (or `WAM_CONFIG`) |
| Installed addon records | `<client>\Interface\wam-state.json` |
| Temporary files / backups | `<client>\Interface\.wam-tmp`, `.wam-backup` |

## Limitations

- CurseForge's file fingerprint matching is not implemented. Addons without
  `X-Curse-Project-ID` are found with `wam identify` or `wam link`.
- WoWInterface and Wago are not supported as sources.
- GitHub addons must publish packaged `.zip` files as release assets; source
  code archives are not used.
- The CurseForge API searches only addon names. Description search scans the
  summaries of the most popular addons (500 by default, `--scan` to change it).

## Development

```
py -m pip install pytest
py -m pytest
```

The tests use a fake WoW folder and fake CurseForge/GitHub clients. They do not
use the network.
