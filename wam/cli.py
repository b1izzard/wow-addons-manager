"""Command line interface: `wam <command> ...`."""

from __future__ import annotations

import argparse
import sys
import textwrap
from pathlib import Path

from . import __version__, ui
from .config import CHANNELS, SECRETS, SETTABLE, SOURCES, Config
from .errors import ConfigError, WamError
from .game import EXPANSION_BY_KEY, FLAVOR_DIRS
from .manager import ERROR, MAYBE, NOFILE, OK, UNTRACKED, UPDATE, Manager, SearchHit, UpdateInfo

EXAMPLES = r"""
examples:
  wam config --wow-path "C:\Program Files (x86)\World of Warcraft" --curseforge-key "<key>"
  wam list                       show installed addons and where they come from
  wam check                      look for new versions
  wam update                     update everything that is outdated
  wam update details dbm         update only the named addons
  wam update -i                  choose the addons to update from a list
  wam search "damage meter"      search CurseForge and GitHub by name and description
  wam install cf:61284           install from CurseForge (project ID or slug)
  wam install gh:owner/repo      install from GitHub releases
  wam identify                   find CurseForge projects for addons with unknown source
"""

_STATUS = {
    OK: ("up to date", "green"),
    UPDATE: ("update available", "yellow"),
    MAYBE: ("update available?", "yellow"),
    NOFILE: ("no download", "red"),
    ERROR: ("error", "red"),
    UNTRACKED: ("unknown source", "dim"),
}


# -- helpers ----------------------------------------------------------------
def _manager(cfg: Config) -> Manager:
    return Manager(cfg)


def _header(m: Manager) -> None:
    g = m.game
    text = f"AddOns: {g.addons_dir}  [{g.expansion.name}, {m.channel} releases]"
    print(ui.paint(text, "dim"))


def _status_cell(info: UpdateInfo) -> tuple[str, str]:
    text, color = _STATUS[info.status]
    if info.message and info.status in (NOFILE, ERROR):
        text = f"{text}: {info.message}"
    return text, color


def _print_infos(infos: list[UpdateInfo]) -> None:
    rows = [
        [i.addon.name, i.installed or "?", i.latest or "-", i.source_label, _status_cell(i)]
        for i in infos
    ]
    ui.table(["Addon", "Installed", "Latest", "Source", "Status"], rows, flex=0)


def _names_preview(names: list[str], limit: int = 8) -> str:
    shown = ", ".join(names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _untracked_hint(m: Manager, count: int, names: list[str]) -> None:
    if not count:
        return
    print(ui.paint(
        f"{count} addon(s) have no known source and were skipped: {_names_preview(names)}.\n"
        "  Use 'wam identify' to look them up on CurseForge, or 'wam link <folder> cf:<id>|gh:<owner>/<repo>'.",
        "dim",
    ))


def _checkable(m: Manager, addons: list) -> list:
    """Addons that can be checked; prints one hint for those needing a CurseForge key."""
    needs_key = [a for a in addons if m.source_for(a) == "curseforge" and m.cf is None]
    if needs_key:
        ui.warn(
            f"{len(needs_key)} CurseForge addon(s) skipped because no API key is configured: "
            f"{_names_preview([a.name for a in needs_key])}.\n"
            "  Get a key at https://console.curseforge.com/ and run: wam config --curseforge-key <key>"
        )
    return [a for a in addons if m.source_for(a) and a not in needs_key]


# -- commands ---------------------------------------------------------------
def cmd_list(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    _header(m)
    addons = m.inventory()
    if args.untracked:
        addons = [a for a in addons if not m.source_for(a)]
    if not addons:
        print("No addons found.")
        return 0
    rows = []
    for a in addons:
        source = m.source_for(a)
        rows.append([
            a.name,
            a.installed_version or "?",
            (a.label, None if source else "dim"),
            ", ".join(a.folder_names) if args.folders else str(len(a.folders)),
        ])
    ui.table(["Addon", "Version", "Source", "Folders"], rows, flex=0)
    untracked = sum(1 for a in m.inventory() if not m.source_for(a))
    print(f"\n{len(m.inventory())} addon(s), {untracked} without a known source.")
    return 0


def cmd_check(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    _header(m)
    addons = m.find(args.names) if args.names else m.inventory()
    tracked = _checkable(m, addons)
    untracked = [a for a in addons if not m.source_for(a)]
    if not tracked:
        print("No addons with a known source to check.")
        _untracked_hint(m, len(untracked), [a.name for a in untracked])
        return 0
    print(f"Checking {len(tracked)} addon(s)...")
    infos = m.check(tracked)
    shown = infos if args.all else [i for i in infos if i.status != OK]
    if shown:
        _print_infos(shown)
    outdated = [i for i in infos if i.needs_update]
    problems = [i for i in infos if i.status in (ERROR, NOFILE)]
    print()
    if any(i.status == MAYBE for i in infos):
        print(ui.paint(
            "'?' = the installed version could not be matched to a release; updating once lets wam track it exactly.",
            "dim",
        ))
    if outdated:
        print(ui.paint(f"{len(outdated)} update(s) available. Run 'wam update' to install them.", "yellow"))
    elif not problems:
        print(ui.paint(f"All {len(infos)} addon(s) are up to date.", "green"))
    current = sum(1 for i in infos if i.status == OK)
    if not args.all and current and (outdated or problems):
        print(ui.paint(f"{current} addon(s) up to date (use --all to list them).", "dim"))
    _untracked_hint(m, len(untracked), [a.name for a in untracked])
    return 0


def _choose(infos: list[UpdateInfo]) -> list[UpdateInfo]:
    if not sys.stdin.isatty():
        raise WamError("--interactive needs an interactive console")
    for n, i in enumerate(infos, 1):
        marker = "?" if i.status == MAYBE else ""
        print(f"  {n:>3}) {i.addon.name}  {i.installed or '?'}{marker} -> {i.latest}  [{i.source_label}]")
    while True:
        try:
            answer = input("Addons to update (e.g. 1 3 5-7, 'all'; empty to cancel): ")
        except EOFError:
            return []
        if not answer.strip():
            return []
        try:
            return [infos[k] for k in ui.parse_selection(answer, len(infos))]
        except ValueError as exc:
            print(f"  {exc}")


def cmd_update(cfg: Config, args: argparse.Namespace) -> int:
    if args.names and args.all:
        raise WamError("give either addon names or --all, not both")
    m = _manager(cfg)
    _header(m)
    addons = m.find(args.names) if args.names else m.inventory()
    untracked = [a for a in addons if not m.source_for(a)]
    if args.names:
        for a in untracked:
            ui.warn(f"{a.name} has no known source; skipping it (see 'wam link' / 'wam identify')")
    tracked = _checkable(m, addons)
    if not tracked:
        print("Nothing to update.")
        return 0

    print(f"Checking {len(tracked)} addon(s) for updates...")
    infos = m.check(tracked)
    for i in infos:
        if i.status in (ERROR, NOFILE):
            ui.warn(f"{i.addon.name}: {i.message}")
    todo = [i for i in infos if i.needs_update or (args.force and i.status == OK)]
    if not todo:
        print(ui.paint("Everything is up to date.", "green"))
        return 0

    if args.interactive:
        todo = _choose(todo)
        if not todo:
            print("Nothing selected.")
            return 0
    else:
        print(f"\n{len(todo)} addon(s) to update:")
        _print_infos(todo)
        print()
    if args.dry_run:
        print("Dry run: nothing was changed.")
        return 0
    if not (args.names or args.interactive or args.yes) and not ui.confirm(f"Update {len(todo)} addon(s)?"):
        print("Cancelled.")
        return 0

    failed = 0
    for i in todo:
        print(f"Updating {i.addon.name} ({i.installed or '?'} -> {i.latest}) ... ", end="", flush=True)
        try:
            notes = m.apply(i)
        except WamError as exc:
            failed += 1
            print(ui.paint("failed", "red"))
            print(f"    {exc}")
            continue
        print(ui.paint("done", "green"))
        for note in notes:
            print(f"    note: {note}")
    ok = len(todo) - failed
    print(f"\n{ok} addon(s) updated" + (ui.paint(f", {failed} failed", "red") if failed else "") + ".")
    return 1 if failed else 0


def _print_hit(hit: SearchHit, width: int) -> None:
    flag = ui.paint("  [installed]", "green") if hit.installed else ""
    print(f"  {ui.paint(hit.ident, 'cyan')}  {ui.paint(hit.name, 'bold')}{flag}")
    facts = []
    if hit.author:
        facts.append(f"by {hit.author}")
    if hit.downloads is not None:
        facts.append(f"{ui.human_count(hit.downloads)} downloads")
    if hit.stars is not None:
        facts.append(f"{ui.human_count(hit.stars)} stars")
    if hit.updated:
        facts.append(f"updated {hit.updated}")
    indent = "      "
    if facts:
        print(indent + ui.paint(" | ".join(facts), "dim"))
    if hit.summary:
        lines = textwrap.wrap(hit.summary, max(30, width - len(indent) - 1))
        for line in lines[:2]:
            print(indent + line)
        if len(lines) > 2:
            print(indent + "...")


def cmd_search(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    query = " ".join(args.query).strip()
    if not query:
        raise WamError("give something to search for")
    sources = list(SOURCES) if args.source == "all" else [args.source]
    if args.source == "all" and m.cf is None:
        sources.remove("curseforge")
        ui.warn("CurseForge is skipped because no API key is configured (wam config --curseforge-key <key>)")
    width = ui.term_width()
    failures = 0
    found = 0
    for source in sources:
        title = f"CurseForge ({m.expansion.name})" if source == "curseforge" else "GitHub"
        try:
            if source == "curseforge":
                hits = m.search_curseforge(query, args.where, args.limit, args.scan)
            else:
                hits = m.search_github(query, args.where, args.limit)
        except WamError as exc:
            failures += 1
            print(ui.paint(f"{title}: ", "bold") + ui.paint(str(exc), "red"))
            continue
        print(ui.paint(f"{title}:", "bold"))
        if not hits:
            print("  no matches")
        for hit in hits:
            _print_hit(hit, width)
        found += len(hits)
        print()
    if found:
        print(ui.paint("Install with: wam install <id>   e.g. wam install cf:12345 or wam install gh:owner/repo", "dim"))
    return 1 if failures == len(sources) else 0


def cmd_install(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    _header(m)

    def confirm(folders: list[str]) -> bool:
        print(f"These folders already exist and will be replaced: {', '.join(folders)}")
        return args.yes or ui.confirm("Continue?", default=False)

    failed = 0
    for spec in args.specs:
        print(f"Installing {spec} ... ", end="", flush=True)
        try:
            name, version, notes = m.install(spec, confirm=confirm)
        except WamError as exc:
            failed += 1
            print(ui.paint("failed", "red"))
            print(f"    {exc}")
            continue
        print(ui.paint("done", "green") + f"  {name} {version or ''}".rstrip())
        for note in notes:
            print(f"    note: {note}")
    return 1 if failed else 0


def cmd_identify(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    _header(m)
    addons = m.find(args.names) if args.names else m.inventory()
    targets = [a for a in addons if a.key is None]
    if not targets:
        print("All addons already have a known source.")
        return 0
    print(f"Looking up {len(targets)} addon(s) on CurseForge...")
    results = m.identify(targets, dry_run=args.dry_run)
    rows = []
    for addon, mod, folders in results:
        if mod is None:
            rows.append([addon.name, ("not found", "dim"), ""])
        elif not folders:
            rows.append([addon.name, (f"cf:{mod['id']}", "green"), "(already covered above)"])
        else:
            rows.append([addon.name, (f"cf:{mod['id']}", "green"), f"{mod.get('name')}  [{', '.join(folders)}]"])
    ui.table(["Addon", "Result", "CurseForge project"], rows, flex=2)
    matched = sum(1 for _, mod, _ in results if mod is not None)
    print(f"\n{matched} of {len(results)} addon(s) identified." + (" (dry run, nothing saved)" if args.dry_run else ""))
    if matched and not args.dry_run:
        print("Run 'wam check' to see whether they are up to date.")
    return 0


def cmd_link(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    addon, key, name = m.link(args.folder, args.source)
    print(f"Linked {', '.join(addon.folder_names)} to {key} ({name}).")
    return 0


def cmd_unlink(cfg: Config, args: argparse.Namespace) -> int:
    m = _manager(cfg)
    for addon, removed in m.unlink(m.find(args.names)):
        if removed:
            print(f"Forgot the source of {addon.name}.")
        else:
            print(f"{addon.name}: nothing to unlink (its source comes from the addon's own .toc file).")
    return 0


def _mask(key: str, value) -> str:
    if value is None:
        return "-"
    if key in SECRETS:
        text = str(value)
        return text[:4] + "..." if len(text) > 8 else "***"
    return str(value)


def cmd_config(cfg: Config, args: argparse.Namespace) -> int:
    changes: dict[str, object] = {}
    if args.set_wow_path is not None:
        path = Path(args.set_wow_path).expanduser()
        if not path.is_dir():
            raise ConfigError(f"{path} is not a folder")
        changes["wow_path"] = str(path.resolve())
    if args.set_flavor is not None:
        changes["flavor"] = args.set_flavor
    if args.game_version is not None:
        changes["game_version"] = None if args.game_version == "auto" else args.game_version
    if args.channel is not None:
        changes["channel"] = args.channel
    if args.prefer is not None:
        changes["prefer_source"] = args.prefer
    if args.keep_backups is not None:
        changes["keep_backups"] = args.keep_backups == "yes"
    if args.curseforge_key is not None:
        changes["curseforge_api_key"] = args.curseforge_key.strip() or None
    if args.github_token is not None:
        changes["github_token"] = args.github_token.strip() or None
    for key in args.unset or []:
        changes[key] = None
    if changes:
        for key, value in changes.items():
            cfg.set(key, value)
        cfg.save()
        print(f"Saved {cfg.path}\n")

    print(ui.paint(f"Configuration ({cfg.path}):", "bold"))
    rows = []
    for key in SETTABLE:
        value, origin = cfg.lookup(key)
        rows.append([key, _mask(key, value), (origin, "dim")])
    ui.table(["Setting", "Value", "From"], rows, flex=1)
    print()
    try:
        m = Manager(cfg)
    except WamError as exc:
        print(ui.paint(str(exc), "yellow"))
        return 0
    g = m.game
    print(f"AddOns folder: {g.addons_dir}" + ("" if g.addons_dir.is_dir() else ui.paint("  (does not exist yet)", "yellow")))
    print(f"Game version:  {g.expansion.name} ({g.expansion_source})")
    print(f"Addons found:  {len(m.inventory())}")
    if m.cf is None:
        print(ui.paint("No CurseForge API key: CurseForge checks and search are disabled. "
                       "Get a key at https://console.curseforge.com/", "yellow"))
    return 0


# -- parser -----------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--wow-path", default=argparse.SUPPRESS, metavar="PATH",
                        help="WoW folder (root, _retail_ etc., Interface or AddOns) for this run")
    common.add_argument("--flavor", default=argparse.SUPPRESS, choices=sorted(FLAVOR_DIRS),
                        help="game client folder to manage for this run (default: retail)")
    common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="plain output")

    parser = argparse.ArgumentParser(
        prog="wam",
        description="World of Warcraft addon manager - updates addons from CurseForge and GitHub.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"wam {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    def add(name: str, help_text: str, aliases: tuple[str, ...] = ()) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=help_text, description=help_text, aliases=list(aliases), parents=[common])

    p = add("list", "list installed addons and their sources", ("ls",))
    p.add_argument("-u", "--untracked", action="store_true", help="only addons without a known source")
    p.add_argument("-f", "--folders", action="store_true", help="show folder names instead of a count")
    p.set_defaults(func=cmd_list)

    p = add("check", "check installed addons for new versions", ("outdated",))
    p.add_argument("names", nargs="*", help="addon names/folders (default: all)")
    p.add_argument("-a", "--all", action="store_true", help="also list addons that are up to date")
    p.set_defaults(func=cmd_check)

    p = add("update", "update all outdated addons, or the ones named", ("up", "upgrade"))
    p.add_argument("names", nargs="*", help="addon names/folders to update (default: all outdated)")
    p.add_argument("-a", "--all", action="store_true", help="update every outdated addon")
    p.add_argument("-i", "--interactive", action="store_true", help="choose from a numbered list")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.add_argument("-n", "--dry-run", action="store_true", help="only show what would be updated")
    p.add_argument("-f", "--force", action="store_true", help="reinstall even if up to date")
    p.set_defaults(func=cmd_update)

    p = add("search", "search for addons by name or description", ("find",))
    p.add_argument("query", nargs="+")
    p.add_argument("--in", dest="where", choices=("name", "description", "all"), default="all",
                   help="what to match (default: all)")
    p.add_argument("-s", "--source", choices=("curseforge", "github", "all"), default="all")
    p.add_argument("-l", "--limit", type=int, default=10, help="results per source (default: 10)")
    p.add_argument("--scan", type=int, default=500,
                   help="CurseForge addons whose descriptions are scanned, most popular first (default: 500)")
    p.set_defaults(func=cmd_search)

    p = add("install", "install addons: cf:<id|slug>, gh:<owner>/<repo> or a URL", ("add",))
    p.add_argument("specs", nargs="+", metavar="SOURCE")
    p.add_argument("-y", "--yes", action="store_true", help="replace existing folders without asking")
    p.set_defaults(func=cmd_install)

    p = add("identify", "find CurseForge projects for addons with an unknown source")
    p.add_argument("names", nargs="*")
    p.add_argument("-n", "--dry-run", action="store_true", help="show matches without saving them")
    p.set_defaults(func=cmd_identify)

    p = add("link", "set the source of an installed addon manually")
    p.add_argument("folder", help="addon folder name in Interface\\AddOns")
    p.add_argument("source", help="cf:<id|slug> or gh:<owner>/<repo>")
    p.set_defaults(func=cmd_link)

    p = add("unlink", "forget a source set by 'link', 'identify' or 'install'")
    p.add_argument("names", nargs="+")
    p.set_defaults(func=cmd_unlink)

    p = sub.add_parser("config", help="show or change settings", description="Show or change settings.")
    p.add_argument("--wow-path", dest="set_wow_path", metavar="PATH", help="World of Warcraft folder")
    p.add_argument("--flavor", dest="set_flavor", choices=sorted(FLAVOR_DIRS), help="client folder to manage")
    p.add_argument("--game-version", choices=["auto", *EXPANSION_BY_KEY],
                   help="override the detected expansion (auto = read it from the client)")
    p.add_argument("--channel", choices=CHANNELS, help="release channel")
    p.add_argument("--prefer", choices=SOURCES, help="source to use when an addon is on both")
    p.add_argument("--keep-backups", choices=("yes", "no"), help="keep the old folders in Interface\\.wam-backup")
    p.add_argument("--curseforge-key", metavar="KEY", help="CurseForge API key (empty string to remove)")
    p.add_argument("--github-token", metavar="TOKEN", help="GitHub token, raises the API rate limit")
    p.add_argument("--unset", action="append", choices=SETTABLE, metavar="SETTING", help="reset a setting")
    p.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="plain output")
    p.set_defaults(func=cmd_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ui.setup_console(no_color=getattr(args, "no_color", False))
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        cfg = Config()
        cfg.overrides = {"wow_path": getattr(args, "wow_path", None), "flavor": getattr(args, "flavor", None)}
        return args.func(cfg, args) or 0
    except KeyboardInterrupt:
        print("\nAborted.", file=sys.stderr)
        return 130
    except ConfigError as exc:
        ui.error(str(exc))
        return 2
    except WamError as exc:
        ui.error(str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
