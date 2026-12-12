#!/bin/bash
# Double-click this file in Finder to start ClassJudge.
cd "$(dirname "$0")" || exit 1
if ! xcode-select -p >/dev/null 2>&1; then
  echo "ClassJudge needs Apple's Command Line Tools (Python 3 and the C++ compiler)."
  echo "A window will open to install them. Run start.command again afterwards."
  xcode-select --install
  read -r -p "Press Enter to close..."
  exit 1
fi
exec /usr/bin/python3 -m classjudge "$@"
