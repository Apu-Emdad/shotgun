# shotgun

A small screenshot and annotate tool for Linux on Wayland.
You draw a rectangle on your live screen, mark it up, and the screenshot is taken when you copy or save.
It is written in Python with GTK4 and reads the screen through xdg-desktop-portal.

Tested only on Ubuntu 26.04 with GNOME 50 so far.

## Install

Build the package, then install it. apt installs the dependencies for you.

```bash
./build-deb.sh
```

```bash
sudo apt install ./shotgun_0.8.0_all.deb
```

Then start it with `shotgun`, or from the app grid.

An icon stays in the top bar. Click it to start a screenshot.
The installed package also starts the icon at login (`shotgun --background`).
To stop that, turn shotgun off in the startup apps settings.

### Right-click menu and shortcut key (GNOME 50)

Ubuntu's top bar does not tell apps which mouse button was used. The package has a small GNOME extension for that.
Log out and in once after installing, then turn it on:

```bash
gnome-extensions enable shotgun@io.github.shotgun
```

Left-click then takes a screenshot. Right-click shows **Set shortcut…** and **Quit**.
The shortcut key starts a screenshot from anywhere while shotgun runs. It is saved in `~/.config/shotgun/shortcut`.
If GNOME already uses the key, like Print, shotgun asks if you want to override it. GNOME gets the key back when shotgun quits.
After an update, log out and in again so that GNOME loads the new version of the extension.
Without the extension, any click takes a screenshot. To quit, run `pkill -f bin/shotgun`.

## Run without installing

Install the dependencies:

```bash
sudo apt install python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-4.0 gir1.2-gstreamer-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base pipewire-bin sound-theme-freedesktop
```

Run it:

```bash
python3 shotgun.py
```

## Use

1. Start shotgun, or click the top bar icon. The screen gets a little darker, but stays live.
2. Drag a rectangle on any monitor. A toolbar appears next to it.
   Drag a side to change the width or height. Drag a corner to change the size and keep the shape.
3. If you like, pick Pen, Arrow, Rectangle or Text, and a colour. For text, click, type, then press Enter.
   Use Select to draw a new rectangle.
4. Copy or save. The screenshot is taken at this moment. The icon stays.

| Key | Action |
|---|---|
| Ctrl+C | Copy to the clipboard |
| Ctrl+S | Save to `~/Pictures/Screenshots` |
| Ctrl+Z | Undo the last mark |
| Esc | Cancel |

## Good to know

- GNOME asks which screens to share the first time you copy or save. Click all your screens, keep
  "Remember this selection" ticked, and click Share. It asks again if you use a screen you did not share.
- This way there is no white flash. If screen sharing does not work, shotgun uses the normal screenshot
  portal, and there GNOME flashes the screen.
- On Wayland, a copied picture is lost if shotgun quits. So paste it first.
- The icon needs a desktop that supports StatusNotifierItem. Ubuntu does. Plain GNOME needs the AppIndicator extension.
  Without it, shotgun closes after each screenshot (after a copy, when you copy something else).
- You cannot select the GNOME top bar. GNOME shows see-through windows only below it.
- One rectangle can cover only one monitor.

## License

MIT, see [LICENSE](LICENSE).
