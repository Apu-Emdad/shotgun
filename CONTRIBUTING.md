# Contributing to shotgun

Bug reports, ideas and pull requests are welcome.

## Report a bug

[Open an issue](https://github.com/Apu-Emdad/shotgun/issues) and tell us:

- what you did, what you expected and what happened
- your distribution, desktop and version (for example Ubuntu 26.04, GNOME 50)
- your monitors: how many, their resolution and scaling
- the output of `shotgun` in a terminal. Quit shotgun first, so that the new copy prints there.

For a new feature, please open an issue before you write the code.

## Set up

See [Run without installing](README.md#run-without-installing). Quit the installed shotgun first,
or your copy hands the screenshot to it and exits.

## Project layout

| Path | What it is |
|---|---|
| `shotgun.py` | The app |
| `extension/` | GNOME Shell extension: top bar icon, menu and shortcut key |
| `icons/` | Toolbar icons |
| `build-deb.sh` | Builds the `.deb` package |

GNOME loads a changed extension only after you log out and in.

## Code style

- Keep it small and simple.
- Use only libraries that are in the Ubuntu repositories.
- Write short, plain comments. Use a docstring in Python, or a `/** */` block in JavaScript,
  for comments longer than one line.

## Pull requests

1. Open an issue, then make a branch such as `fix/12-short-name` or `feat/12-short-name`.
2. Use [conventional commit](https://www.conventionalcommits.org) messages, such as `fix: ... (closes #12)`.
3. Keep one change per pull request.
4. There are no automated tests, so say what you tested by hand. For changes to the screen windows
   or the capture, test Copy and Save, and two monitors if you have them.

Your contribution is released under the [MIT license](LICENSE).
