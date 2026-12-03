"""A real GTK3 window panel for the minimal agent (not a Cinnamon applet popup).

The applet popup kept closing on its own; a real top-level window stays open, behaves
like any app, and gives native Gtk.ComboBoxText dropdowns (Excel-like lists). It talks to
the same flat files as everything else: reads state/ui.json, writes state/inbox.txt and
state/overrides.json. No sockets.

Run: python3 -m minimal_agent.panel
"""
import json
import os
import time

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, Pango  # noqa: E402

from . import config  # noqa: E402

POLL_MS = 1500


def _ui_path():
    return config.abspath(config.get("ui", "path", "state/ui.json"), "state/ui.json")


def _inbox_path():
    return config.abspath(config.get("ui", "inbox", "state/inbox.txt"), "state/inbox.txt")


def _overrides_path():
    return os.path.join(config.root(), "state", "overrides.json")


def _read_ui():
    try:
        with open(_ui_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _read_overrides():
    try:
        with open(_overrides_path(), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def _set_override(key, value):
    obj = _read_overrides()
    obj[key] = value
    os.makedirs(os.path.dirname(_overrides_path()), exist_ok=True)
    tmp = _overrides_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.replace(tmp, _overrides_path())


def _send(text):
    with open(_inbox_path(), "a", encoding="utf-8") as fh:
        fh.write(text + "\n")


class Panel(Gtk.Window):
    def __init__(self):
        super().__init__(title="Minimal Agent")
        self.set_default_size(int(config.get("ui", "panel_width", 460)),
                              int(config.get("ui", "panel_height", 720)))
        self.set_keep_above(bool(config.get("ui", "keep_above", True)))
        self._last_sig = ""
        self._srv_sig = ""

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_border_width(10)
        self.add(outer)

        # ── header: title + tokens ──
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(label="Minimal Agent", xalign=0)
        title.set_markup("<b>Minimal Agent</b>")
        header.pack_start(title, False, False, 0)
        self.tok_label = Gtk.Label(xalign=1)
        header.pack_end(self.tok_label, False, False, 0)
        outer.pack_start(header, False, False, 0)

        self.orch_label = Gtk.Label(xalign=0)
        self.orch_label.set_markup("<span color='#7a8595'>orchestrateur: —</span>")
        outer.pack_start(self.orch_label, False, False, 0)

        self.workers_label = Gtk.Label(xalign=0)
        self.workers_label.set_markup("<span color='#6ab06a'>workers: —</span>")
        outer.pack_start(self.workers_label, False, False, 0)

        # ── servers row ──
        self.servers_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        outer.pack_start(self.servers_box, False, False, 0)

        # ── settings (native combo boxes) ──
        self.settings_grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        self.settings_grid.set_margin_top(4)
        outer.pack_start(self.settings_grid, False, False, 0)
        self._combos = {}
        outer.pack_start(Gtk.Separator(), False, False, 4)

        # ── chat log ──
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(440)
        scroller.set_vexpand(True)
        self.log = Gtk.TextView()
        self.log.set_editable(False)
        self.log.set_cursor_visible(False)
        self.log.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_buf = self.log.get_buffer()
        self.log_buf.create_tag("me", foreground="#c9a227", weight=Pango.Weight.BOLD)
        self.log_buf.create_tag("orch", foreground="#5aa0ff")
        self.log_buf.create_tag("worker", foreground="#6ab06a")
        self.log_buf.create_tag("tool", foreground="#b3a06a", style=Pango.Style.ITALIC)
        self.log_buf.create_tag("sys", foreground="#8b949e")
        scroller.add(self.log)
        outer.pack_start(scroller, True, True, 0)

        # ── compose ──
        compose = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Message à l'orchestrateur…")
        self.entry.connect("activate", self._on_send)
        compose.pack_start(self.entry, True, True, 0)
        send = Gtk.Button(label="Envoyer")
        send.connect("clicked", self._on_send)
        compose.pack_start(send, False, False, 0)
        outer.pack_start(compose, False, False, 0)

        self._build_settings()
        self._refresh()
        GLib.timeout_add(POLL_MS, self._tick)

    # ── settings: real dropdown lists ──
    def _build_settings(self):
        ui = _read_ui()
        models = ui.get("models") or []
        cur_model = (ui.get("orchestrator") or {}).get("model", "")
        ovr = _read_overrides()

        self._add_combo(0, "Modèle orchestrateur", models,
                        ovr.get("roles.orchestrator", cur_model), "roles.orchestrator")
        self._add_combo(1, "Modèle worker", models,
                        ovr.get("roles.worker", ""), "roles.worker")
        self._add_combo(2, "Effort orchestrateur", ["none", "low", "medium", "high"],
                        ovr.get("limits.orchestrator_effort", "medium"), "limits.orchestrator_effort")
        self._add_combo(3, "Avance projet (h)", ["1", "2", "4", "8"],
                        str(ovr.get("daemon.idle_hours", "1")), "daemon.idle_hours", numeric=True)
        self._add_combo(4, "Intervalle serveurs (s)", ["5", "10", "30", "60"],
                        str(ovr.get("daemon.server_poll_s", "10")), "daemon.server_poll_s", numeric=True)

    def _add_combo(self, row, label, options, current, key, numeric=False):
        lbl = Gtk.Label(label=label, xalign=0)
        self.settings_grid.attach(lbl, 0, row, 1, 1)
        combo = Gtk.ComboBoxText()
        for opt in options:
            combo.append_text(str(opt))
        # select current if present
        model = combo.get_model()
        sel = 0
        for i, opt in enumerate(options):
            if str(opt) == str(current):
                sel = i
                break
        if options:
            combo.set_active(sel)
        combo.connect("changed", self._on_combo_changed, key, numeric)
        self.settings_grid.attach(combo, 1, row, 1, 1)
        self._combos[key] = combo

    def _on_combo_changed(self, combo, key, numeric):
        val = combo.get_active_text()
        if val is None:
            return
        _set_override(key, int(val) if numeric else val)

    # ── send ──
    def _on_send(self, _w):
        text = self.entry.get_text().strip()
        if not text:
            return
        _send(text)
        self.entry.set_text("")

    # ── periodic refresh ──
    def _tick(self):
        self._refresh()
        return True

    def _sig(self, d):
        ms = d.get("messages") or []
        tc = d.get("tool_calls") or []
        lm = ms[-1]["ts"] if ms else 0
        lt = tc[-1]["ts"] if tc else 0
        return "%d:%s:%d:%s" % (len(ms), lm, len(tc), lt)

    def _refresh(self):
        d = _read_ui()
        if not d:
            return
        tot = (d.get("tokens") or {}).get("total", 0)
        self.tok_label.set_markup("<span color='#5aa0ff'>%s tok</span>"
                                  % format(tot, ",").replace(",", " "))

        o = d.get("orchestrator") or {}
        prov = " (%s)" % o["provider"] if o.get("provider") else ""
        self.orch_label.set_markup("<span color='#7a8595'>orchestrateur: %s%s</span>"
                                   % (o.get("model", "—"), prov))

        w = d.get("workers") or []
        self.workers_label.set_markup("<span color='#6ab06a'>workers: %s</span>"
                                      % (", ".join(w) if w else "—"))

        srv_sig = json.dumps(d.get("servers") or [])
        if srv_sig != self._srv_sig:
            self._srv_sig = srv_sig
            self._render_servers(d.get("servers") or [])

        sig = self._sig(d)
        if sig != self._last_sig:
            self._last_sig = sig
            self._render_log(d)

    def _render_servers(self, servers):
        for c in self.servers_box.get_children():
            c.destroy()
        if not servers:
            lbl = Gtk.Label()
            lbl.set_markup("<span color='#8b949e'>serveurs: —</span>")
            self.servers_box.pack_start(lbl, False, False, 0)
        else:
            for s in servers:
                up = bool(s.get("up"))
                lbl = Gtk.Label()
                color = "#3fb950" if up else "#8b949e"
                mark = "●" if up else "○"
                lbl.set_markup("<span color='%s'>%s %s</span>" % (color, mark, s.get("name")))
                self.servers_box.pack_start(lbl, False, False, 0)
        self.servers_box.show_all()

    def _render_log(self, d):
        self.log_buf.set_text("")
        items = []
        for c in d.get("tool_calls") or []:
            items.append((c.get("ts", 0), "tool", c))
        for m in d.get("messages") or []:
            items.append((m.get("ts", 0), "msg", m))
        items.sort(key=lambda x: x[0])
        for ts, kind, data in items[-200:]:
            if kind == "tool":
                self._append("▸ %s: %s\n" % (data.get("agent"), data.get("command")), "tool")
            else:
                agent = data.get("agent", "?")
                k = kind
                if data.get("kind") == "from_user" or agent == "moi":
                    tag = "me"
                elif data.get("kind") == "to_user" or agent == "orchestrator":
                    tag = "orch"
                elif str(agent).startswith("worker"):
                    tag = "worker"
                else:
                    tag = "sys"
                self._append("[%s] %s\n" % (agent, data.get("text", "")), tag)
        # scroll to bottom
        adj = self.log.get_parent().get_vadjustment() if self.log.get_parent() else None
        end = self.log_buf.get_end_iter()
        self.log.scroll_to_iter(end, 0.0, False, 0.0, 1.0)

    def _append(self, text, tag):
        end = self.log_buf.get_end_iter()
        self.log_buf.insert_with_tags_by_name(end, text, tag)


def run():
    win = Panel()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    run()
