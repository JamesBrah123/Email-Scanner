#!/bin/bash
cd "$(dirname "$0")" || exit 1
finish() { echo; read -r -p "Press Return to close this window." _; exit "$1"; }

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 isn't installed yet. Get it from https://www.python.org/downloads/"
  echo "then open this file again."
  finish 1
fi
if ! python3 -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 9) and tkinter.TkVersion >= 8.6 else 1)" >/dev/null 2>&1; then
  echo "Your Python is too old or can't draw windows (it needs Tkinter 8.6)."
  echo "Install the latest Python from https://www.python.org/downloads/ - it includes everything -"
  echo "then open this file again. (Homebrew users: brew install python-tk)"
  finish 1
fi
echo "Installing the password helper (keyring)..."
python3 -m pip install --user --quiet --disable-pip-version-check keyring >/dev/null 2>&1 \
  || echo "(Couldn't install keyring - setup will offer to save the app password in config.json.)"
python3 mail_popup.py --setup
finish $?
