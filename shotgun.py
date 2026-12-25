#!/usr/bin/env python3
"""
shotgun - a small screenshot and annotate tool for Wayland.

Flow:
  1. Put a see-through window over each monitor. The live screen stays visible.
  2. Drag a rectangle, then mark it up (pen, arrow, rectangle, text).
  3. On Copy or Save, take one frame of the screen through xdg-desktop-portal,
     cut out the rectangle and draw the marks on it.

Keys: Esc close, Ctrl+C copy, Ctrl+S save, Ctrl+Z undo.

A top bar icon stays while shotgun runs. A click on it starts a screenshot.
"shotgun --background" shows only the icon. It is used at login.
"""
import io
import math
import os
import subprocess
import sys
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

try:
    gi.require_version("GdkWayland", "4.0")
    from gi.repository import GdkWayland
except (ValueError, ImportError):
    GdkWayland = None

PORTAL = "org.freedesktop.portal.Desktop"
SAVE_DIR = os.path.expanduser("~/Pictures/Screenshots")
TOKEN_FILE = os.path.join(GLib.get_user_state_dir(), "shotgun", "screen-token")
ICON_DIRS = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons"),
             "/usr/share/shotgun/icons"]
LINE_WIDTH = 4
SOUND = "/usr/share/sounds/freedesktop/stereo/screen-capture.oga"
MARKER = 8  # size of the position marker, see Overlay.find_offset
GRAB = 8  # how close to the border of the rectangle a drag resizes it
MIN_SIZE = 10  # smallest rectangle when resizing
CURSORS = {"n": "ns-resize", "s": "ns-resize", "e": "ew-resize", "w": "ew-resize",
           "nw": "nwse-resize", "se": "nwse-resize",
           "ne": "nesw-resize", "sw": "nesw-resize"}

CSS = """
window.shotgun-overlay { background: none; }
.shotgun-bar { background: @theme_bg_color; border-radius: 8px; padding: 6px; }
"""

WATCHER = "org.kde.StatusNotifierWatcher"
PANEL_NAME = "io.github.shotgun.Panel"  # owned by our GNOME extension
ICON_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

ICON_XML = """
<node><interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <signal name="NewStatus"><arg name="status" type="s"/></signal>
</interface></node>
"""

MENU_XML = """
<node><interface name="com.canonical.dbusmenu">
  <property name="Version" type="u" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout">
    <arg name="parentId" type="i" direction="in"/>
    <arg name="recursionDepth" type="i" direction="in"/>
    <arg name="propertyNames" type="as" direction="in"/>
    <arg name="revision" type="u" direction="out"/>
    <arg name="layout" type="(ia{sv}av)" direction="out"/>
  </method>
  <method name="GetGroupProperties">
    <arg name="ids" type="ai" direction="in"/>
    <arg name="propertyNames" type="as" direction="in"/>
    <arg name="properties" type="a(ia{sv})" direction="out"/>
  </method>
  <method name="GetProperty">
    <arg name="id" type="i" direction="in"/>
    <arg name="name" type="s" direction="in"/>
    <arg name="value" type="v" direction="out"/>
  </method>
  <method name="Event">
    <arg name="id" type="i" direction="in"/>
    <arg name="eventId" type="s" direction="in"/>
    <arg name="data" type="v" direction="in"/>
    <arg name="timestamp" type="u" direction="in"/>
  </method>
  <method name="EventGroup">
    <arg name="events" type="a(isvu)" direction="in"/>
    <arg name="idErrors" type="ai" direction="out"/>
  </method>
  <method name="AboutToShow">
    <arg name="id" type="i" direction="in"/>
    <arg name="needUpdate" type="b" direction="out"/>
  </method>
  <method name="AboutToShowGroup">
    <arg name="ids" type="ai" direction="in"/>
    <arg name="updatesNeeded" type="ai" direction="out"/>
    <arg name="idErrors" type="ai" direction="out"/>
  </method>
</interface></node>
"""


class Denied(Exception):
    """The user did not allow the screenshot."""


def portal_request(interface, method, signature, args, options):
    """
    Call a portal method and wait for its answer. Returns the result dict.

    The answer comes later as a Response signal on a request object, so we
    subscribe to that signal first and then run a loop until it arrives.
    """
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    token = "shotgun%d" % time.monotonic_ns()
    request_path = "/org/freedesktop/portal/desktop/request/%s/%s" % (sender, token)
    result = {}
    loop = GLib.MainLoop()

    def on_response(conn, snd, obj, iface, sig, params):
        result["code"], result["data"] = params.unpack()
        loop.quit()

    sub = bus.signal_subscribe(
        PORTAL, "org.freedesktop.portal.Request", "Response",
        request_path, None, Gio.DBusSignalFlags.NONE, on_response,
    )
    options = {**options, "handle_token": GLib.Variant("s", token)}
    try:
        bus.call_sync(
            PORTAL, "/org/freedesktop/portal/desktop", interface, method,
            GLib.Variant(signature, (*args, options)), GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE, -1, None,
        )
        loop.run()
    finally:
        bus.signal_unsubscribe(sub)
    if result["code"] != 0:
        raise Denied(method)
    return result["data"]


def capture():
    """
    Take a picture of the whole desktop with the Screenshot portal.

    GNOME flashes the screens white for this, and an app cannot turn that off.
    So it is only used when ScreenCast does not work. Returns a Gio.File.
    """
    data = portal_request("org.freedesktop.portal.Screenshot", "Screenshot", "(sa{sv})",
                          ("",), {"interactive": GLib.Variant("b", False)})
    return Gio.File.new_for_uri(data["uri"])


class ScreenCast:
    """
    Reads frames of one monitor through the ScreenCast portal. No flash.

    The desktop asks once which monitors to share. It then gives us a token,
    so it does not have to ask the next time.
    """

    CAST = "org.freedesktop.portal.ScreenCast"

    def __init__(self, position, parent):
        # Loaded only now, to keep shotgun small while it waits
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        for part in ("pipewiresrc", "videoconvert", "appsink"):
            if not Gst.ElementFactory.find(part):
                raise LookupError("GStreamer has no " + part)
        self.gst = Gst
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.session = self.pipeline = None
        self.fd = -1
        try:
            node = self.open_session(position, parent, self.read_token())
            if node is None:
                # This monitor was not shared before, so ask again
                self.close()
                node = self.open_session(position, parent, None)
            if node is None:
                raise LookupError("this monitor was not shared")
            self.start_pipeline(node)
        except BaseException:
            self.close()
            raise

    def open_session(self, position, parent, token):
        """Start a session. Returns the stream id of the monitor, or None."""
        data = portal_request(self.CAST, "CreateSession", "(a{sv})", (), {
            "session_handle_token": GLib.Variant("s", "shotgun%d" % time.monotonic_ns())})
        self.session = data["session_handle"]
        options = {
            "types": GLib.Variant("u", 1),  # monitors
            "multiple": GLib.Variant("b", True),
            "cursor_mode": GLib.Variant("u", 1),  # no mouse pointer
            "persist_mode": GLib.Variant("u", 2),  # remember the choice
        }
        if token:
            options["restore_token"] = GLib.Variant("s", token)
        portal_request(self.CAST, "SelectSources", "(oa{sv})", (self.session,), options)
        data = portal_request(self.CAST, "Start", "(osa{sv})", (self.session, parent), {})
        # A token works only once. Each start gives a new one.
        self.write_token(data.get("restore_token", ""))
        for node, props in data["streams"]:
            if tuple(props.get("position", ())) == position:
                return node
        return None

    def start_pipeline(self, node):
        answer, fds = self.bus.call_with_unix_fd_list_sync(
            PORTAL, "/org/freedesktop/portal/desktop", self.CAST, "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (self.session, {})), GLib.VariantType("(h)"),
            Gio.DBusCallFlags.NONE, -1, None, None)
        self.fd = fds.get(answer.unpack()[0])
        self.pipeline = self.gst.parse_launch(
            "pipewiresrc fd=%d path=%d ! videoconvert ! video/x-raw,format=BGRx ! "
            "appsink name=sink max-buffers=1 drop=true sync=false" % (self.fd, node))
        self.pipeline.set_state(self.gst.State.PLAYING)

    def frame(self):
        """The newest frame as a cairo surface, or None if there is none yet."""
        sample = self.pipeline.get_by_name("sink").get_property("last-sample")
        if sample is None:
            return None
        size = sample.get_caps().get_structure(0)
        w, h = size.get_value("width"), size.get_value("height")
        buf = sample.get_buffer()
        data = bytearray(buf.extract_dup(0, buf.get_size()))
        return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, w, h, w * 4)

    def close(self):
        if self.pipeline:
            self.pipeline.set_state(self.gst.State.NULL)
            self.pipeline = None
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1
        if self.session:
            self.bus.call(
                PORTAL, self.session, "org.freedesktop.portal.Session", "Close",
                None, None, Gio.DBusCallFlags.NONE, -1, None, None)
            self.session = None

    @staticmethod
    def read_token():
        try:
            with open(TOKEN_FILE) as f:
                return f.read()
        except OSError:
            return None

    @staticmethod
    def write_token(token):
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(TOKEN_FILE, "w") as f:
            f.write(token)


def load_surface(gfile):
    """Load an image file into a cairo surface at its real pixel size."""
    texture = Gdk.Texture.new_from_file(gfile)
    w, h = texture.get_width(), texture.get_height()
    stride = w * 4
    downloader = Gdk.TextureDownloader.new(texture)
    downloader.set_format(Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
    data = bytearray(downloader.download_bytes()[0].get_data())
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, w, h, stride)


def delete_capture(gfile):
    """The portal saves the capture as a file. It was made for us, so remove it."""
    try:
        gfile.delete(None)
    except GLib.Error:
        pass


def play_sound():
    """Play the capture sound, unless system sounds are turned off."""
    schema = "org.gnome.desktop.sound"
    source = Gio.SettingsSchemaSource.get_default()
    if source and source.lookup(schema, True):
        if not Gio.Settings.new(schema).get_boolean("event-sounds"):
            return
    try:
        player = subprocess.Popen(["pw-play", SOUND], stderr=subprocess.DEVNULL)
    except OSError:
        return
    # Lets the finished player go away. Without this it would stay as a zombie.
    GLib.child_watch_add(GLib.PRIORITY_DEFAULT, player.pid, lambda *_args: None)


def draw_annotations(cr, annots):
    """Draw all marks. Coordinates are window pixels."""
    lw = LINE_WIDTH
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_width(lw)
    for a in annots:
        cr.set_source_rgba(*a["color"])
        kind = a["kind"]
        if kind == "pen":
            pts = a["pts"]
            cr.move_to(*pts[0])
            for p in pts[1:]:
                cr.line_to(*p)
            cr.stroke()
        elif kind == "rect":
            (x1, y1), (x2, y2) = a["p1"], a["p2"]
            cr.rectangle(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
            cr.stroke()
        elif kind == "arrow":
            (x1, y1), (x2, y2) = a["p1"], a["p2"]
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            angle = math.atan2(y2 - y1, x2 - x1)
            head = lw * 5
            for side in (-0.5, 0.5):
                cr.move_to(x2, y2)
                cr.line_to(x2 - head * math.cos(angle + side),
                           y2 - head * math.sin(angle + side))
                cr.stroke()
        elif kind == "text":
            size = lw * 6
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(size)
            cr.move_to(a["p"][0], a["p"][1] + size)
            cr.show_text(a["text"])


class Overlay(Gtk.ApplicationWindow):
    """
    See-through window that covers one monitor.

    It is maximized, not fullscreen, because GNOME paints black behind
    fullscreen windows. A maximized window does not cover the top bar.
    """

    TOOLS = [("Select or resize", "select"), ("Pen", "pen"), ("Arrow", "arrow"),
             ("Rectangle", "rect"), ("Text", "text")]

    def __init__(self, app, monitor=None):
        super().__init__(application=app, title="shotgun", decorated=False)
        self.app = app
        self.monitor = monitor
        self.tool = "select"
        self.sel = None  # selected rectangle (x, y, w, h) in window pixels
        self.annots = []
        self.current = None
        self.selecting = False
        self.resizing = None  # (border, rectangle before the drag)
        self.capturing = False
        self.marker = None
        self.color = Gdk.RGBA()
        self.color.parse("#e53935")
        self.start = (0, 0)
        self.add_css_class("shotgun-overlay")

        self.area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.area.set_draw_func(self.on_draw)
        self.area.set_cursor_from_name("crosshair")
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.on_drag_begin)
        drag.connect("drag-update", self.on_drag_update)
        drag.connect("drag-end", self.on_drag_end)
        self.area.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self.on_motion)
        self.area.add_controller(motion)

        self.bar = self.build_toolbar()
        layers = Gtk.Overlay()
        layers.set_child(self.area)
        layers.add_overlay(self.bar)
        self.set_child(layers)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.connect("close-request", self.on_close)

        if monitor is None:
            self.maximize()

    def show_on_monitor(self):
        """
        Open on self.monitor, for every window after the first one.

        Wayland lets us pick a monitor only for fullscreen windows. So ask for
        fullscreen there, then switch to maximized. GNOME would show a black
        screen if we drew anything in between. So give it a moment to answer
        before we go on and draw. GTK does not tell us when the answer is in.
        """
        self.fullscreen_on_monitor(self.monitor)
        self.present()
        self.unfullscreen()
        self.maximize()
        end = time.monotonic() + 0.15
        while time.monotonic() < end:
            self.get_display().sync()
            time.sleep(0.005)

    def build_toolbar(self):
        bar = Gtk.Box(spacing=6, halign=Gtk.Align.START, valign=Gtk.Align.START,
                      visible=False)
        bar.add_css_class("shotgun-bar")
        first = None
        for label, tool in self.TOOLS:
            btn = Gtk.ToggleButton(icon_name="shotgun-%s-symbolic" % tool, tooltip_text=label)
            if first is None:
                first = btn
                btn.set_active(True)
            else:
                btn.set_group(first)
            btn.connect("toggled", self.on_tool, tool)
            bar.append(btn)

        color_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(), tooltip_text="Colour")
        color_btn.set_rgba(self.color)
        color_btn.connect("notify::rgba", self.on_color)
        bar.append(color_btn)

        for label, icon, handler in (
                ("Undo (Ctrl+Z)", "edit-undo-symbolic", self.undo),
                ("Copy (Ctrl+C)", "edit-copy-symbolic", self.copy),
                ("Save (Ctrl+S)", "document-save-symbolic", self.save)):
            btn = Gtk.Button(icon_name=icon, tooltip_text=label)
            btn.connect("clicked", lambda b, h=handler: h())
            bar.append(btn)
        return bar

    def show_toolbar(self):
        """Put the toolbar under the rectangle, or above it if there is no room."""
        x, y, w, h = self.sel
        self.bar.set_visible(True)
        # The measured size includes the margins, so clear the old position first
        self.bar.set_margin_start(0)
        self.bar.set_margin_top(0)
        size = self.bar.get_preferred_size()[1]
        gap = 6
        top = y + h + gap
        if top + size.height > self.area.get_height():
            top = y - size.height - gap
        if top < 0:
            # No room above either, so put it inside the rectangle
            top = y + h - size.height - gap
        left = min(x, self.area.get_width() - size.width)
        self.bar.set_margin_start(int(max(left, 0)))
        self.bar.set_margin_top(int(max(top, 0)))

    # ---- toolbar and keys ----

    def on_tool(self, btn, tool):
        if btn.get_active():
            self.tool = tool

    def on_color(self, btn, _pspec):
        self.color = btn.get_rgba()

    def on_close(self, _window):
        self.app.close_overlays()
        return True

    def on_key(self, ctrl, keyval, keycode, state):
        if self.app.busy and keyval != Gdk.KEY_Escape:
            return True
        # The focus can be on one monitor and the rectangle on the other
        target = self.app.selected_overlay()
        ctrl_down = state & Gdk.ModifierType.CONTROL_MASK
        if keyval == Gdk.KEY_Escape:
            self.app.close_overlays()
        elif target and ctrl_down and keyval == Gdk.KEY_z:
            target.undo()
        elif target and ctrl_down and keyval == Gdk.KEY_c:
            target.copy()
        elif target and ctrl_down and keyval == Gdk.KEY_s:
            target.save()
        else:
            return False
        return True

    # ---- drawing ----

    def rgba(self):
        c = self.color
        return (c.red, c.green, c.blue, c.alpha)

    def on_draw(self, area, cr, w, h):
        if self.capturing:
            # Stay see-through while the screenshot is taken
            if self.marker:
                cr.set_source_rgb(1, 0, 1)
                cr.rectangle(self.marker[0], self.marker[1], MARKER, MARKER)
                cr.fill()
            return
        # Dim the screen, but keep the selected rectangle clear
        cr.set_source_rgba(0, 0, 0, 0.35)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(0, 0, w, h)
        if self.sel:
            cr.rectangle(*self.sel)
        cr.fill()
        if self.sel:
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.5)
            cr.rectangle(*self.sel)
            cr.stroke()
            x, y, sw, sh = self.sel
            for hx in (x, x + sw / 2, x + sw):
                for hy in (y, y + sh / 2, y + sh):
                    if (hx, hy) != (x + sw / 2, y + sh / 2):
                        cr.rectangle(hx - 3, hy - 3, 6, 6)
            cr.fill()
            cr.rectangle(*self.sel)
            cr.clip()
            draw_annotations(cr, self.annots + ([self.current] if self.current else []))

    def clamp(self, x, y):
        return (min(max(x, 0), self.area.get_width()),
                min(max(y, 0), self.area.get_height()))

    # ---- mouse ----

    def border_at(self, px, py):
        """Which border of the rectangle is at this point: "n", "se", ... or ""."""
        if not self.sel or self.tool != "select":
            return ""
        x, y, w, h = self.sel
        if not (x - GRAB <= px <= x + w + GRAB and y - GRAB <= py <= y + h + GRAB):
            return ""
        # Take the nearer side, so that small rectangles work too
        up, down = abs(py - y), abs(py - y - h)
        left, right = abs(px - x), abs(px - x - w)
        border = ""
        if min(up, down) <= GRAB:
            border += "n" if up < down else "s"
        if min(left, right) <= GRAB:
            border += "w" if left < right else "e"
        return border

    def on_motion(self, _ctrl, x, y):
        if not self.resizing:
            self.area.set_cursor_from_name(CURSORS.get(self.border_at(x, y), "crosshair"))

    def resize(self, dx, dy):
        """Move one side freely, or a corner while keeping the shape."""
        border, (x, y, w, h) = self.resizing
        width, height = self.area.get_width(), self.area.get_height()
        # Free space on the side that moves
        room_w = x + w if "w" in border else width - x
        room_h = y + h if "n" in border else height - y
        new_w = w + (-dx if "w" in border else dx)
        new_h = h + (-dy if "n" in border else dy)
        if len(border) == 2:
            factor = max(new_w / w, new_h / h, MIN_SIZE / min(w, h))
            factor = min(factor, room_w / w, room_h / h)
            new_w, new_h = w * factor, h * factor
        elif border in "ew":
            new_w, new_h = min(max(new_w, MIN_SIZE), room_w), h
        else:
            new_w, new_h = w, min(max(new_h, MIN_SIZE), room_h)
        self.sel = (x + w - new_w if "w" in border else x,
                    y + h - new_h if "n" in border else y, new_w, new_h)

    def on_drag_begin(self, gesture, x, y):
        if self.app.busy:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        self.start = self.clamp(x, y)
        self.selecting = False
        border = self.border_at(x, y)
        self.resizing = (border, self.sel) if border else None
        if self.resizing:
            self.bar.set_visible(False)
        elif self.tool == "text":
            self.ask_text(x, y)
        elif self.tool == "pen":
            self.current = {"kind": "pen", "color": self.rgba(), "pts": [self.start]}

    def on_drag_update(self, gesture, dx, dy):
        _ok, x, y = gesture.get_start_point()
        s, cur = self.start, self.clamp(x + dx, y + dy)
        if self.resizing:
            self.resize(dx, dy)
        elif self.tool == "select":
            w, h = abs(cur[0] - s[0]), abs(cur[1] - s[1])
            if not self.selecting:
                # A click or a tiny move must not lose the current rectangle
                if w < 4 or h < 4:
                    return
                self.selecting = True
                # Only one rectangle at a time, over all monitors
                self.app.clear_selection()
            self.sel = (min(s[0], cur[0]), min(s[1], cur[1]), max(w, 1), max(h, 1))
        elif self.tool == "pen" and self.current:
            self.current["pts"].append(cur)
        elif self.tool in ("arrow", "rect"):
            self.current = {"kind": self.tool, "color": self.rgba(), "p1": s, "p2": cur}
        self.area.queue_draw()

    def on_drag_end(self, gesture, dx, dy):
        if self.tool == "select":
            if self.selecting or self.resizing:
                self.resizing = None
                self.show_toolbar()
        elif self.current:
            self.annots.append(self.current)
            self.current = None
        self.area.queue_draw()

    def ask_text(self, x, y):
        """Show a small entry at the click point. Enter adds the text."""
        pos = self.start
        color = self.rgba()
        pop = Gtk.Popover()
        pop.set_parent(self.area)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        entry = Gtk.Entry()
        pop.set_child(entry)

        def on_activate(e):
            text = e.get_text()
            if text:
                self.annots.append({"kind": "text", "color": color, "p": pos, "text": text})
                self.area.queue_draw()
            pop.popdown()

        entry.connect("activate", on_activate)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()
        entry.grab_focus()

    def clear(self):
        self.sel = None
        self.annots = []
        self.bar.set_visible(False)
        self.area.queue_draw()

    def undo(self):
        if self.annots:
            self.annots.pop()
            self.area.queue_draw()

    # ---- taking the screenshot ----

    def pick_marker(self):
        """Choose a window corner outside the rectangle for the marker."""
        x, y, w, h = self.sel
        right = self.area.get_width() - MARKER
        bottom = self.area.get_height() - MARKER
        for mx, my in ((0, 0), (right, 0), (0, bottom), (right, bottom)):
            if (mx + MARKER + 2 < x or mx > x + w + 2
                    or my + MARKER + 2 < y or my > y + h + 2):
                return (mx, my)
        return None

    def find_offset(self, image, left, top, scale):
        """
        Find where this window starts inside its monitor, or None if not found.

        Wayland does not tell us how much space the top bar or a dock takes.
        So we draw a small marker in a corner and look for it in the image.
        """
        gap_x, gap_y = self.gaps()
        if gap_x == 0 and gap_y == 0:
            return (0, 0)
        if self.marker:
            data, stride = image.get_data(), image.get_stride()
            mx, my = left + self.marker[0], top + self.marker[1]
            x1, x2 = int(mx * scale), int((mx + gap_x + MARKER) * scale)
            y1, y2 = int(my * scale), int((my + gap_y + MARKER) * scale)
            for y in range(y1, min(y2, image.get_height())):
                row = bytes(data[y * stride + x1 * 4:y * stride + x2 * 4])
                for i in range(0, len(row) - 12, 4):
                    # The fourth byte of a pixel has no meaning in a frame
                    if all(row[i + n:i + n + 3] == b"\xff\x00\xff" for n in (0, 4, 8, 12)):
                        px = (x1 + i // 4) / scale
                        return (math.floor(px + 0.001) - mx,
                                math.floor(y / scale + 0.001) - my)
        return None

    def gaps(self):
        """How much smaller this window is than its monitor."""
        geo = self.monitor.get_geometry()
        return (geo.width - self.area.get_width(), geo.height - self.area.get_height())

    def take(self, done):
        """Take the screenshot now, then call done(picture)."""
        if self.app.busy or not self.sel:
            return
        self.app.busy = True
        self.marker = self.pick_marker()
        for win in self.app.overlays:
            win.bar.set_visible(False)
        GLib.idle_add(self.start_cast, done)

    def cancelled(self):
        """True if Esc closed the windows while the screenshot was being taken."""
        return self not in self.app.overlays

    def clear_windows(self):
        """Make all our windows fully see-through."""
        for win in self.app.overlays:
            win.capturing = True
            win.area.queue_draw()

    def window_handle(self):
        """Name of this window for the portal, so its dialog opens on top of it."""
        surface = self.get_surface()
        if not GdkWayland or not isinstance(surface, GdkWayland.WaylandToplevel):
            return ""
        found = []
        loop = GLib.MainLoop()

        def on_handle(_toplevel, handle, *_args):
            found.append(handle)
            loop.quit()

        if not surface.export_handle(on_handle):
            return ""
        timer = GLib.timeout_add(1000, loop.quit)
        loop.run()
        if not found:
            return ""
        GLib.source_remove(timer)
        return "wayland:" + found[0]

    def start_cast(self, done):
        geo = self.monitor.get_geometry()
        began = time.monotonic()
        try:
            cast = ScreenCast((geo.x, geo.y), self.window_handle())
        except Denied:
            self.failed()
            return
        except Exception as error:  # whatever is wrong, the other way may work
            print("ScreenCast does not work:", error, file=sys.stderr)
            self.start_screenshot(done)
            return
        # If GNOME asked for permission, its dialog may still be fading out
        delay = 700 if time.monotonic() - began > 1.5 else 200
        GLib.timeout_add(20, self.wait_for_cast, cast, done, delay, time.monotonic() + 4)

    def wait_for_cast(self, cast, done, delay, end):
        if self.cancelled():
            cast.close()
            return False
        if cast.frame():
            # Frames are coming. Clear our windows, and use a frame after that.
            self.clear_windows()
            GLib.timeout_add(delay, self.take_frame, cast, done, 20)
            return False
        if time.monotonic() < end:
            return True
        print("ScreenCast gave no picture", file=sys.stderr)
        cast.close()
        self.start_screenshot(done)
        return False

    def take_frame(self, cast, done, tries):
        if self.cancelled():
            cast.close()
            return
        image = cast.frame()
        scale = image.get_width() / self.monitor.get_geometry().width
        if self.marker and tries and self.find_offset(image, 0, 0, scale) is None:
            # The clear windows are not on the screen yet
            GLib.timeout_add(50, self.take_frame, cast, done, tries - 1)
            return
        cast.close()
        play_sound()  # with the other way, GNOME plays it
        done(self.render(image, 0, 0, scale))
        self.app.close_overlays()

    def start_screenshot(self, done):
        if self.cancelled():
            return
        self.clear_windows()
        # Give the compositor time to show the clear windows
        GLib.timeout_add(150, self.take_screenshot, done)

    def take_screenshot(self, done):
        if self.cancelled():
            return
        began = time.monotonic()
        try:
            gfile = capture()
        except (Denied, GLib.Error):
            self.failed()
            return
        if time.monotonic() - began > 1.5:
            # GNOME asked for permission first. Its dialog may still be fading
            # out in this picture, so take a new one.
            delete_capture(gfile)
            GLib.timeout_add(500, self.take_screenshot, done)
            return
        image = load_surface(gfile)
        delete_capture(gfile)
        if self.cancelled():
            return
        # This picture shows all monitors. It can have more pixels than the
        # desktop size (HiDPI).
        monitors = [m.get_geometry() for m in self.get_display().get_monitors()]
        min_x = min(g.x for g in monitors)
        min_y = min(g.y for g in monitors)
        scale = image.get_width() / (max(g.x + g.width for g in monitors) - min_x)
        geo = self.monitor.get_geometry()
        done(self.render(image, geo.x - min_x, geo.y - min_y, scale))
        self.app.close_overlays()

    def failed(self):
        print("Screenshot failed or was denied.", file=sys.stderr)
        if self.cancelled():
            return
        self.app.busy = False
        for win in self.app.overlays:
            win.capturing = False
            win.area.queue_draw()
        self.show_toolbar()
        Gtk.AlertDialog(
            message="shotgun could not take a screenshot",
            detail="Try again. When GNOME asks, click all your screens, then Share.",
        ).show(self)

    def render(self, image, left, top, scale):
        """
        Cut the rectangle out of the image and draw the marks on it.

        left and top say where this monitor starts in the image.
        """
        offset = self.find_offset(image, left, top, scale)
        # Not found when the rectangle fills the window. Bars are most often at
        # the top and left.
        off_x, off_y = offset if offset else self.gaps()

        x, y, w, h = self.sel
        px = round((left + off_x + x) * scale)
        py = round((top + off_y + y) * scale)
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, round(w * scale), round(h * scale))
        cr = cairo.Context(out)
        cr.set_source_surface(image, -px, -py)
        cr.paint()
        cr.scale(scale, scale)
        cr.translate(-x, -y)
        draw_annotations(cr, self.annots)
        return out

    def copy(self):
        self.take(self.to_clipboard)

    def save(self):
        self.take(self.to_file)

    def to_clipboard(self, picture):
        buf = io.BytesIO()
        picture.write_to_png(buf)
        png = GLib.Bytes.new(buf.getvalue())
        clipboard = self.get_clipboard()
        clipboard.set_content(Gdk.ContentProvider.new_for_bytes("image/png", png))
        # On Wayland the clipboard dies with the app, so stay alive with no
        # window until something else is copied.
        app = self.app
        app.hold()

        def on_changed(c):
            if not c.is_local():
                c.disconnect(handler)
                app.release()

        handler = clipboard.connect("changed", on_changed)

    def to_file(self, picture):
        os.makedirs(SAVE_DIR, exist_ok=True)
        # Same name style as GNOME's own screenshots. Never replace a file.
        name = time.strftime("Screenshot From %Y-%m-%d %H-%M-%S")
        path = os.path.join(SAVE_DIR, name + ".png")
        number = 1
        while os.path.exists(path):
            path = os.path.join(SAVE_DIR, "%s-%d.png" % (name, number))
            number += 1
        picture.write_to_png(path)
        print("Saved", path)


class TopBarIcon:
    """
    Icon in the top bar. A click on it calls on_click.

    GTK4 has no such icon, so this speaks the StatusNotifierItem and dbusmenu
    D-Bus interfaces directly.

    Ubuntu's top bar does not tell apps about a single click. It only opens the
    menu of the icon. So we give it a menu with one empty line, and start when
    it says the menu opened. Hiding the icon closes that menu at once. The icon
    comes back when the screenshot is done.

    Our GNOME extension shows a better icon, which knows left and right clicks.
    While it is active, this icon stays hidden.
    """

    ICON = {
        "Category": GLib.Variant("s", "ApplicationStatus"),
        "Id": GLib.Variant("s", "shotgun"),
        "Title": GLib.Variant("s", "shotgun"),
        "IconName": GLib.Variant("s", "applets-screenshooter-symbolic"),
        "ItemIsMenu": GLib.Variant("b", True),
        "Menu": GLib.Variant("o", MENU_PATH),
    }
    MENU = {
        "Version": GLib.Variant("u", 3),
        "TextDirection": GLib.Variant("s", "ltr"),
        "Status": GLib.Variant("s", "normal"),
        "IconThemePath": GLib.Variant("as", []),
    }
    MENU_ITEMS = {
        0: {"children-display": GLib.Variant("s", "submenu")},
        1: {"label": GLib.Variant("s", " ")},
    }

    def __init__(self, bus, on_click, on_shown):
        """on_shown runs when a top bar takes the icon."""
        self.bus = bus
        self.on_click = on_click
        self.on_shown = on_shown
        self.visible = True
        self.extension = False
        for path, xml, call, prop in (
                (ICON_PATH, ICON_XML, None, self.icon_property),
                (MENU_PATH, MENU_XML, self.on_menu_call, self.menu_property)):
            bus.register_object(
                path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, prop, None)
        # Runs now if the top bar is ready, and again each time it restarts
        Gio.bus_watch_name_on_connection(
            bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self.on_watcher, None)
        Gio.bus_watch_name_on_connection(
            bus, PANEL_NAME, Gio.BusNameWatcherFlags.NONE,
            lambda *_args: self.set_extension(True), lambda *_args: self.set_extension(False))

    def on_watcher(self, bus, _name, _owner):
        bus.call(
            WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (ICON_PATH,)), None,
            Gio.DBusCallFlags.NONE, -1, None, self.on_registered)

    def on_registered(self, bus, result):
        try:
            bus.call_finish(result)
        except GLib.Error as error:
            print("No top bar icon:", error.message, file=sys.stderr)
            return
        self.on_shown()

    def set_extension(self, active):
        self.extension = active
        self.set_visible(self.visible)
        if active:
            self.on_shown()

    def status(self):
        return "Active" if self.visible and not self.extension else "Passive"

    def set_visible(self, visible):
        self.visible = visible
        self.bus.emit_signal(
            None, ICON_PATH, "org.kde.StatusNotifierItem", "NewStatus",
            GLib.Variant("(s)", (self.status(),)))

    def icon_property(self, conn, snd, obj, iface, name):
        return GLib.Variant("s", self.status()) if name == "Status" else self.ICON[name]

    def menu_property(self, conn, snd, obj, iface, name):
        return self.MENU[name]

    def on_event(self, event):
        if event == "opened":
            self.set_visible(False)
            GLib.idle_add(self.on_click)

    def on_menu_call(self, conn, snd, obj, iface, method, params, invocation):
        args = params.unpack()
        items = self.MENU_ITEMS
        reply = None
        if method == "GetLayout":
            children = []
            if args[0] == 0 and args[1] != 0:
                children = [GLib.Variant("(ia{sv}av)", (1, items[1], []))]
            layout = (args[0], items.get(args[0], {}), children)
            reply = GLib.Variant("(u(ia{sv}av))", (1, layout))
        elif method == "GetGroupProperties":
            ids = [i for i in args[0] or items if i in items]
            reply = GLib.Variant("(a(ia{sv}))", ([(i, items[i]) for i in ids],))
        elif method == "GetProperty":
            value = items.get(args[0], {}).get(args[1], GLib.Variant("s", ""))
            reply = GLib.Variant("(v)", (value,))
        elif method == "Event":
            self.on_event(args[1])
        elif method == "EventGroup":
            for event in args[0]:
                self.on_event(event[1])
            reply = GLib.Variant("(ai)", ([],))
        elif method == "AboutToShow":
            reply = GLib.Variant("(b)", (False,))
        elif method == "AboutToShowGroup":
            reply = GLib.Variant("(aiai)", ([], []))
        invocation.return_value(reply)


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.shotgun",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.overlays = []
        self.icon = None
        self.held = False
        self.busy = False  # a screenshot is being taken

    def do_startup(self):
        Gtk.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        for folder in ICON_DIRS:
            theme.add_search_path(folder)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_args: self.quit())
        self.add_action(quit_action)
        self.icon = TopBarIcon(self.get_dbus_connection(), self.activate, self.stay)

    def do_command_line(self, command_line):
        if "--background" in command_line.get_arguments():
            # At login the top bar may not be ready yet, so wait for it
            self.stay()
        else:
            self.activate()
        return 0

    def stay(self):
        """Keep running with no window. Without a top bar icon we do not do this."""
        if not self.held:
            self.held = True
            self.hold()

    def do_activate(self):
        if self.overlays:
            return
        # The first window opens on the monitor in use. When we know which one
        # that is, cover the others too.
        first = Overlay(self)
        self.overlays = [first]
        first.present()
        first.get_surface().connect("enter-monitor", self.on_first_monitor, first)

    def on_first_monitor(self, surface, monitor, first):
        if first.monitor:
            return
        first.monitor = monitor
        for other in first.get_display().get_monitors():
            if other != monitor:
                win = Overlay(self, other)
                self.overlays.append(win)
                win.show_on_monitor()

    def selected_overlay(self):
        return next((w for w in self.overlays if w.sel), None)

    def clear_selection(self):
        for win in self.overlays:
            win.clear()

    def close_overlays(self):
        wins, self.overlays = self.overlays, []
        for win in wins:
            win.destroy()
        self.busy = False
        self.icon.set_visible(True)


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
