/**
 * Top bar icon for shotgun
 *
 * Left-click starts a screenshot, right-click opens a menu to set a shortcut
 * key or quit. The icon and the shortcut only work while shotgun runs.
 * shotgun hides its own icon while this extension owns PANEL_NAME.
 */
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Dialog from 'resource:///org/gnome/shell/ui/dialog.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as ModalDialog from 'resource:///org/gnome/shell/ui/modalDialog.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

const APP_NAME = 'io.github.shotgun';
const APP_PATH = '/io/github/shotgun';
const PANEL_NAME = 'io.github.shotgun.Panel';
const SHORTCUT_FILE = GLib.build_filenamev(
    [GLib.get_user_config_dir(), 'shotgun', 'shortcut']);

function callApp(method, params) {
    Gio.DBus.session.call(
        APP_NAME, APP_PATH, 'org.freedesktop.Application', method, params,
        null, Gio.DBusCallFlags.NO_AUTO_START, -1, null,
        (bus, result) => {
            try {
                bus.call_finish(result);
            } catch (e) {
                console.warn(`shotgun: ${e.message}`);
            }
        });
}

function takeScreenshot() {
    callApp('Activate', new GLib.Variant('(a{sv})', [{}]));
}

/**
 * Turn a key press into a shortcut like "<Ctrl><Alt>s"
 *
 * Returns null for keys that cannot be a shortcut: a modifier alone, or a
 * normal key without Ctrl, Alt or Super, because then you could not type it.
 */
function shortcutFromEvent(event) {
    const [key] = Clutter.keyval_convert_case(event.get_key_symbol());
    const name = Clutter.keyval_name(key);
    if (!name || /^(Control|Shift|Alt|Super|Meta|Hyper|ISO|Caps|Num)_/.test(name))
        return null;

    const state = event.get_state();
    const {CONTROL_MASK, MOD1_MASK, MOD4_MASK, SUPER_MASK, SHIFT_MASK} = Clutter.ModifierType;
    const mods = [
        [CONTROL_MASK, '<Ctrl>'],
        [MOD1_MASK, '<Alt>'],
        [MOD4_MASK | SUPER_MASK, '<Super>'],
    ].filter(([mask]) => state & mask).map(([, text]) => text).join('');
    if (!mods && !/^(F\d+|Print|Pause|Scroll_Lock|XF86.*)$/.test(name))
        return null;
    return `${mods}${state & SHIFT_MASK ? '<Shift>' : ''}${name}`;
}

/** "<Ctrl><Alt>s" becomes "Ctrl+Alt+S". */
function readable(shortcut) {
    const [, mods, key] = shortcut.match(/^((?:<\w+>)*)(.+)$/);
    return mods.replace(/<(\w+)>/g, '$1+') + (key.length === 1 ? key.toUpperCase() : key);
}

/**
 * The global shortcut key. It is kept in SHORTCUT_FILE.
 *
 * If GNOME already uses the key, we cannot grab it. Then we catch the key press
 * just before GNOME acts on it. GNOME's settings do not change, so GNOME has
 * the key back as soon as shotgun quits.
 */
class Shortcut {
    constructor() {
        this.value = '';
        try {
            const [, data] = GLib.file_get_contents(SHORTCUT_FILE);
            this.value = new TextDecoder().decode(data).trim();
        } catch {
            // No shortcut was set yet
        }
        this._action = Meta.KeyBindingAction.NONE;
        this._signalId = global.display.connect('accelerator-activated',
            (_display, action) => {
                if (action === this._action)
                    takeScreenshot();
            });
        this._filterId = 0;
        this.grab();
    }

    /** Start using the key. If GNOME uses it too, take it over. */
    grab() {
        this.release();
        if (!this.value || this._tryGrab(this.value))
            return;
        this._filterId = global.window_manager.connect('filter-keybinding', () => {
            const event = Clutter.get_current_event();
            if (Main.actionMode !== Shell.ActionMode.NORMAL ||
                event?.type() !== Clutter.EventType.KEY_PRESS ||
                shortcutFromEvent(event) !== this.value)
                return false;
            takeScreenshot();
            return true;
        });
    }

    _tryGrab(value) {
        const action = global.display.grab_accelerator(
            value, Meta.KeyBindingFlags.IGNORE_AUTOREPEAT);
        if (action === Meta.KeyBindingAction.NONE)
            return false;
        this._action = action;
        Main.wm.allowKeybinding(
            Meta.external_binding_name_for_action(action), Shell.ActionMode.NORMAL);
        return true;
    }

    release() {
        if (this._filterId)
            global.window_manager.disconnect(this._filterId);
        this._filterId = 0;
        if (this._action !== Meta.KeyBindingAction.NONE)
            global.display.ungrab_accelerator(this._action);
        this._action = Meta.KeyBindingAction.NONE;
    }

    /** Whether something else already uses this key. */
    isTaken(value) {
        this.release();
        const free = this._tryGrab(value);
        this.release();
        return !free;
    }

    /** Save a new key, or '' for none. */
    save(value) {
        this.value = value;
        GLib.mkdir_with_parents(GLib.path_get_dirname(SHORTCUT_FILE), 0o755);
        GLib.file_set_contents(SHORTCUT_FILE, value);
    }

    destroy() {
        this.release();
        global.display.disconnect(this._signalId);
    }
}

const ShortcutDialog = GObject.registerClass(
class ShotgunShortcutDialog extends ModalDialog.ModalDialog {
    _init(shortcut) {
        super._init();
        this._shortcut = shortcut;
        // Free the current key, so that it can be pressed here too
        shortcut.release();
        // Pause GNOME's own shortcuts, so that every key press comes to us
        const wm = global.window_manager;
        const filterId = wm.connect('filter-keybinding', () => true);
        this.connect('destroy', () => {
            wm.disconnect(filterId);
            shortcut.grab();
        });

        this._content = new Dialog.MessageDialogContent({
            title: 'Press the new shortcut',
            description: shortcut.value
                ? `Now: ${readable(shortcut.value)}` : 'For example Ctrl+Alt+S',
        });
        this.contentLayout.add_child(this._content);
        this._setButtons(shortcut.value ? ['Remove', ''] : null);
    }

    /** Cancel, and one more button that saves the given key. */
    _setButtons(extra) {
        this.clearButtons();
        this.addButton({label: 'Cancel', action: () => this.close()});
        if (extra) {
            const [label, value] = extra;
            this.addButton({label, action: () => this._use(value)});
        }
    }

    _use(value) {
        this._shortcut.save(value);
        this.close();
    }

    _choose(value) {
        if (!this._shortcut.isTaken(value)) {
            this._use(value);
            return;
        }
        this._content.title = `Override ${readable(value)}?`;
        this._content.description =
            'GNOME already uses this key. shotgun can use it instead while it runs. ' +
            'GNOME gets it back when you quit shotgun. Or press another key.';
        this._setButtons(['Override', value]);
    }

    vfunc_captured_event(event) {
        if (event.type() !== Clutter.EventType.KEY_PRESS)
            return super.vfunc_captured_event(event);
        if (event.get_key_symbol() === Clutter.KEY_Escape) {
            this.close();
            return Clutter.EVENT_STOP;
        }
        const value = shortcutFromEvent(event);
        if (value)
            this._choose(value);
        else if (Clutter.keysym_to_unicode(event.get_key_symbol()))
            this._content.description = 'Use it together with Ctrl, Alt or Super.';
        return Clutter.EVENT_STOP;
    }
});

const Icon = GObject.registerClass(
class ShotgunIcon extends PanelMenu.Button {
    _init(shortcut) {
        super._init(0.5, 'shotgun');
        // GNOME 50 opens the menu on every click with this. We choose ourselves.
        this._clickGesture?.set_enabled(false);
        this.add_child(new St.Icon({
            icon_name: 'applets-screenshooter-symbolic',
            style_class: 'system-status-icon',
        }));
        const item = this.menu.addAction('', () => new ShortcutDialog(shortcut).open());
        this.menu.connect('open-state-changed', () => {
            item.label.text = shortcut.value
                ? `Change shortcut (${readable(shortcut.value)})…` : 'Set shortcut…';
        });
        this.menu.addAction('Quit', () =>
            callApp('ActivateAction', new GLib.Variant('(sava{sv})', ['quit', [], {}])));
    }

    vfunc_event(event) {
        const type = event.type();
        const pressed = type === Clutter.EventType.BUTTON_PRESS;
        if (pressed && event.get_button() === Clutter.BUTTON_SECONDARY) {
            this.menu.toggle();
            return Clutter.EVENT_STOP;
        }
        if (type === Clutter.EventType.TOUCH_BEGIN ||
            (pressed && event.get_button() === Clutter.BUTTON_PRIMARY)) {
            this.menu.close();
            takeScreenshot();
            return Clutter.EVENT_STOP;
        }
        return Clutter.EVENT_PROPAGATE;
    }
});

export default class ShotgunExtension extends Extension {
    enable() {
        this._ownId = Gio.bus_own_name(
            Gio.BusType.SESSION, PANEL_NAME, Gio.BusNameOwnerFlags.NONE,
            null, null, null);
        this._watchId = Gio.bus_watch_name(
            Gio.BusType.SESSION, APP_NAME, Gio.BusNameWatcherFlags.NONE,
            () => this._showIcon(), () => this._hideIcon());
    }

    disable() {
        Gio.bus_unwatch_name(this._watchId);
        Gio.bus_unown_name(this._ownId);
        this._watchId = this._ownId = null;
        this._hideIcon();
    }

    _showIcon() {
        if (this._icon)
            return;
        this._shortcut = new Shortcut();
        this._icon = new Icon(this._shortcut);
        Main.panel.addToStatusArea(this.uuid, this._icon);
    }

    _hideIcon() {
        this._icon?.destroy();
        this._icon = null;
        this._shortcut?.destroy();
        this._shortcut = null;
    }
}
