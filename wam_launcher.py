"""Entry point used by PyInstaller to build a standalone wam.exe (see build_exe.bat)."""

from wam.cli import main

raise SystemExit(main())
