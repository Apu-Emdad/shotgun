/**
 * Top bar icon for shotgun
 *
 * Left-click starts a screenshot, right-click opens a menu with Quit.
 * The icon is only there while shotgun runs. shotgun hides its own icon
 * while this extension owns PANEL_NAME.
 */
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

const APP_NAME = 'io.github.shotgun';
const APP_PATH = '/io/github/shotgun';
const PANEL_NAME = 'io.github.shotgun.Panel';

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

const Icon = GObject.registerClass(
class ShotgunIcon extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'shotgun');
        // GNOME 50 opens the menu on every click with this. We choose ourselves.
        this._clickGesture?.set_enabled(false);
        this.add_child(new St.Icon({
            icon_name: 'applets-screenshooter-symbolic',
            style_class: 'system-status-icon',
        }));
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
            callApp('Activate', new GLib.Variant('(a{sv})', [{}]));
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
        this._icon = new Icon();
        Main.panel.addToStatusArea(this.uuid, this._icon);
    }

    _hideIcon() {
        this._icon?.destroy();
        this._icon = null;
    }
}
