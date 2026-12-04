"""GTK3 window panel for the minimal agent.

Flat files only (no sockets): reads state/ui.json, writes state/inbox.txt (user messages)
and state/overrides.json (settings). A real top-level window — stays open, native scroll,
selection and copy, and native Gtk.ComboBoxText dropdowns.

Layout: a fixed server-status strip on top (always visible, no tab), then a Gtk.Notebook
with two tabs — Discussion (chat bubbles) and Réglages (all the knobs) — and a fixed
compose bar at the bottom.

Run: python3 -m engine.panel
"""
import json
import os
import re
import time

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib  # noqa: E402

from . import config  # noqa: E402
from . import project  # noqa: E402
from . import todo  # noqa: E402
from . import ui  # noqa: E402

POLL_MS = 1500
INFO_MS = 3000


def _mute_flag_path():
    return config.abspath(config.get("voice", "mute_flag", "state/voice_muted"),
                          "state/voice_muted")


def _is_muted():
    return os.path.exists(_mute_flag_path())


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


def _esc(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _md_inline(line):
    """Single line of inline markdown -> Pango markup: **bold**, `code`."""
    segs = []
    pos = 0
    for mm in re.finditer(r"\*\*([^*]+)\*\*|`([^`]+)`", str(line)):
        if mm.start() > pos:
            segs.append(_esc(line[pos:mm.start()]))
        if mm.group(1) is not None:
            segs.append("<b>%s</b>" % _esc(mm.group(1)))
        else:
            segs.append("<tt>%s</tt>" % _esc(mm.group(2)))
        pos = mm.end()
    if pos < len(line):
        segs.append(_esc(line[pos:]))
    return "".join(segs)


# Light markdown -> Pango markup for a bubble: **bold**, `code`, bullets, pipe tables.
def _md_to_markup(text):
    lines = []
    for line in str(text).split("\n"):
        # pipe table row -> aligned monospace, drop the |---| separator line
        if re.match(r"^\s*\|.*\|\s*$", line):
            if re.match(r"^\s*\|[\s:|-]+\|\s*$", line):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            lines.append("<tt>  %s</tt>" % _esc("  │  ".join(cells)))
            continue
        # bullet
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        prefix = ""
        if m:
            prefix = m.group(1) + "• "
            line = m.group(2)
        # inline **bold** and `code`
        segs = []
        pos = 0
        for mm in re.finditer(r"\*\*([^*]+)\*\*|`([^`]+)`", line):
            if mm.start() > pos:
                segs.append(_esc(line[pos:mm.start()]))
            if mm.group(1) is not None:
                segs.append("<b>%s</b>" % _esc(mm.group(1)))
            else:
                segs.append("<tt>%s</tt>" % _esc(mm.group(2)))
            pos = mm.end()
        if pos < len(line):
            segs.append(_esc(line[pos:]))
        lines.append(prefix + "".join(segs))
    return "\n".join(lines)


# Anthracite dark theme — forced, regardless of the desktop theme.
DARK_CSS = b"""
window, .background { background-color: #1e2128; color: #e6e6e6; }
label, view, text { color: #e6e6e6; }
entry {
    background-color: #262b33; color: #e6e6e6; border: 1px solid #333a44;
    border-radius: 6px; padding: 5px 8px; caret-color: #e6e6e6;
}
entry:focus { border-color: #4a7fb5; }
button {
    background-color: #2a3039; color: #e6e6e6; border: 1px solid #3a424d;
    border-radius: 6px; padding: 5px 12px;
}
button label { color: #e6e6e6; }
button:hover { background-color: #333b46; }
button.send-btn {
    background-color: #3a6ea5; background-image: none; color: #ffffff; font-weight: bold;
    border: 1px solid #4a7fb5; border-radius: 6px; padding: 5px 16px;
    box-shadow: none; outline-style: none; outline-width: 0; -gtk-outline-radius: 0;
}
button.send-btn:hover { background-color: #4a7fb5; }
button.send-btn:active { background-color: #2f5a86; }
button.send-btn label {
    background-color: transparent; background-image: none; border: none;
    box-shadow: none; color: #ffffff; font-weight: bold;
}
combobox button, combobox box.linked button {
    background-color: #262b33; color: #e6e6e6; border: 1px solid #333a44;
    border-radius: 6px; padding: 3px 8px;
}
combobox button label, combobox cellview, combobox text { color: #e6e6e6; }
combobox window, combobox menu, combobox popup, cellview {
    background-color: #262b33; color: #e6e6e6;
}
combobox arrow { color: #e6e6e6; -gtk-icon-source: none; }
spinbutton { background-color: #262b33; color: #e6e6e6; border: 1px solid #333a44; border-radius: 6px; }
notebook, notebook > header, notebook > header > tabs { background-color: #1e2128; border: none; }
notebook tab { background-color: #262b33; color: #b8c0cc; padding: 4px 14px; border: none; }
notebook tab:checked { background-color: #2f3844; color: #ffffff; }
notebook stack, notebook > stack { background-color: #1e2128; }
separator { background-color: #333a44; }
scrolledwindow { background-color: #171a20; }
scrollbar { background-color: #1e2128; }
scrollbar slider { background-color: #454d59; border-radius: 6px; min-width: 8px; min-height: 8px; }
scrollbar slider:hover { background-color: #566070; }
menu, popover, .menu { background-color: #262b33; color: #e6e6e6; }
tooltip { background-color: #2a3039; color: #e6e6e6; }
.bubble-me    { background-color: #4a3f1e; border-radius: 10px; padding: 8px 12px; }
.bubble-orch  { background-color: #223a52; border-radius: 10px; padding: 8px 12px; }
.bubble-worker{ background-color: #23401f; border-radius: 10px; padding: 8px 12px; }
.bubble-sys   { background-color: #2a2f38; border-radius: 10px; padding: 8px 12px; }
.md-table     { background-color: rgba(255,255,255,0.03); border-radius: 6px; padding: 4px 8px; }
"""


def _apply_dark_theme():
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk as _Gtk
    provider = _Gtk.CssProvider()
    provider.load_from_data(DARK_CSS)
    screen = Gdk.Screen.get_default()
    if screen is not None:
        _Gtk.StyleContext.add_provider_for_screen(
            screen, provider, _Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class Panel(Gtk.Window):
    def __init__(self):
        super().__init__(title="Minimal Agent")
        self.set_default_size(int(config.get("ui", "panel_width", 560)),
                              int(config.get("ui", "panel_height", 760)))
        self.set_keep_above(bool(config.get("ui", "keep_above", False)))
        # window icon: the LA mark (la-active.svg) I drew for the applet, now on the panel too
        try:
            _icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.svg")
            if os.path.exists(_icon):
                self.set_icon_from_file(_icon)
                Gtk.Window.set_default_icon_from_file(_icon)
        except Exception:
            pass
        self._last_sig = ""
        self._srv_sig = ""
        self._last_stream = ""

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_border_width(10)
        self.add(outer)

        # ── fixed header: title + mute + tokens ──
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(xalign=0)
        title.set_markup("<b>Maya</b>")
        header.pack_start(title, False, False, 0)
        self.mute_btn = Gtk.Button()
        self.mute_btn.connect("clicked", self._on_mute_clicked)
        header.pack_end(self.mute_btn, False, False, 0)
        self.tok_label = Gtk.Label(xalign=1)
        header.pack_end(self.tok_label, False, False, 0)
        outer.pack_start(header, False, False, 0)
        self._refresh_mute_label()

        self.orch_label = Gtk.Label(xalign=0)
        outer.pack_start(self.orch_label, False, False, 0)

        # project loaded line, directly under the orchestrator model
        self.project_label = Gtk.Label(xalign=0)
        outer.pack_start(self.project_label, False, False, 0)

        # active workers + their current task title, right under the project line
        self.workers_label = Gtk.Label(xalign=0)
        self.workers_label.set_line_wrap(True)
        outer.pack_start(self.workers_label, False, False, 0)

        # ── fixed server strip (always visible, no tab) — two lines:
        #    line 1: the base servers, line 2: the LA voice residents (asr/tts/kws/indra) ──
        self.servers_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.servers_line1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.servers_line2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.servers_box.pack_start(self.servers_line1, False, False, 0)
        self.servers_box.pack_start(self.servers_line2, False, False, 0)
        outer.pack_start(self.servers_box, False, False, 0)

        # ── activity bar (just under the servers): pulses while the model is working ──
        self.progress = Gtk.ProgressBar()
        self.progress.set_pulse_step(0.12)
        self.progress.set_text("")
        self._pulsing = False
        outer.pack_start(self.progress, False, False, 0)
        outer.pack_start(Gtk.Separator(), False, False, 2)

        # ── notebook: Discussion + Réglages + Skills ──
        self.notebook = Gtk.Notebook()
        outer.pack_start(self.notebook, True, True, 0)

        # Discussion tab (chat bubbles)
        chat_scroll = Gtk.ScrolledWindow()
        chat_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        chat_scroll.set_vexpand(True)
        self.chat_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.chat_box.set_margin_start(4)
        self.chat_box.set_margin_end(4)
        self.chat_box.set_margin_top(4)
        chat_scroll.add(self.chat_box)
        self.chat_scroll = chat_scroll
        self._chat_pos = 0.0             # saved scroll offset (restored when coming back to Discussion)
        self._chat_near_bottom = True
        self.notebook.append_page(chat_scroll, Gtk.Label(label="Discussion"))

        # Réglages tab (all the knobs)
        set_scroll = Gtk.ScrolledWindow()
        set_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.settings_grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.settings_grid.set_margin_start(10)
        self.settings_grid.set_margin_top(10)
        self.settings_grid.set_margin_end(10)
        self.settings_grid.set_margin_bottom(10)
        self._settings_rows = 0
        set_scroll.add(self.settings_grid)
        self.notebook.append_page(set_scroll, Gtk.Label(label="Réglages"))

        # Skills tab: list on the left, selected skill body on the right (rendered markdown)
        skills_pane = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        skills_pane.set_margin_start(6)
        skills_pane.set_margin_end(6)
        skills_pane.set_margin_top(6)
        skills_pane.set_margin_bottom(6)
        self.skills_store = Gtk.ListStore(int, str, str)   # id, name, tags
        self.skills_view = Gtk.TreeView(model=self.skills_store)
        self.skills_view.set_size_request(200, -1)
        for i, title in ((0, "id"), (1, "skill")):
            self.skills_view.append_column(
                Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=i))
        sel = self.skills_view.get_selection()
        sel.connect("changed", self._on_skill_selected)
        sk_list_scroll = Gtk.ScrolledWindow()
        sk_list_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sk_list_scroll.set_size_request(200, -1)
        sk_list_scroll.add(self.skills_view)
        skills_pane.pack_start(sk_list_scroll, False, False, 0)

        sk_body_scroll = Gtk.ScrolledWindow()
        sk_body_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.skills_body_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.skills_body_box.set_margin_start(4)
        self.skills_body_box.set_margin_end(4)
        sk_body_scroll.add(self.skills_body_box)
        skills_pane.pack_start(sk_body_scroll, True, True, 0)
        self.notebook.append_page(skills_pane, Gtk.Label(label="Skills"))
        self._load_skills()

        # Info tab: live system picture (GPU / RAM / network / system) from board.py
        info_scroll = Gtk.ScrolledWindow()
        info_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.info_box.set_margin_start(8)
        self.info_box.set_margin_end(8)
        self.info_box.set_margin_top(8)
        info_scroll.add(self.info_box)
        self.info_scroll = info_scroll          # real notebook page widget (NOT info_box.get_parent(), which is the internal viewport -> page_num -1)
        self.notebook.append_page(info_scroll, Gtk.Label(label="Info"))
        self._info_at = 0.0
        self._render_info()

        # ── fixed compose bar (always visible) ──
        compose = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Message à l'orchestrateur…")
        self.entry.connect("activate", self._on_send)
        compose.pack_start(self.entry, True, True, 0)
        send = Gtk.Button(label="Envoyer")
        send.get_style_context().add_class("send-btn")
        send.connect("clicked", self._on_send)
        compose.pack_start(send, False, False, 0)
        outer.pack_start(compose, False, False, 0)

        self._build_settings()
        self._refresh()
        self.notebook.connect("switch-page", self._on_page_switch)
        GLib.timeout_add(POLL_MS, self._tick)
        GLib.timeout_add(80, self._tick_progress)
        # Info tab has its OWN timer: it must refresh even while a stuck tool keeps _tick
        # short-circuiting, and independent of the chat-chrono logic.
        GLib.timeout_add(INFO_MS, self._tick_info)

    # ── settings: all the knobs, as real dropdowns / spinbuttons ──
    def _build_settings(self):
        ui = _read_ui()
        models = ui.get("models") or []
        cur_model = (ui.get("orchestrator") or {}).get("model", "")
        ovr = _read_overrides()

        def sec(text):
            lbl = Gtk.Label(xalign=0)
            lbl.set_markup("<b>%s</b>" % _esc(text))
            lbl.set_margin_top(6)
            self.settings_grid.attach(lbl, 0, self._settings_rows, 2, 1)
            self._settings_rows += 1

        def combo(label, options, current, key):
            lbl = Gtk.Label(label=label, xalign=0)
            self.settings_grid.attach(lbl, 0, self._settings_rows, 1, 1)
            cb = Gtk.ComboBoxText()
            for opt in options:
                cb.append_text(str(opt))
            sel = 0
            for i, opt in enumerate(options):
                if str(opt) == str(current):
                    sel = i
                    break
            if options:
                cb.set_active(sel)
            cb.connect("changed", self._on_combo, key)
            self.settings_grid.attach(cb, 1, self._settings_rows, 1, 1)
            self._settings_rows += 1

        def spin(label, value, lo, hi, step, key):
            lbl = Gtk.Label(label=label, xalign=0)
            self.settings_grid.attach(lbl, 0, self._settings_rows, 1, 1)
            sp = Gtk.SpinButton.new_with_range(lo, hi, step)
            try:
                sp.set_value(float(value))
            except Exception:
                pass
            sp.connect("value-changed", self._on_spin, key)
            self.settings_grid.attach(sp, 1, self._settings_rows, 1, 1)
            self._settings_rows += 1

        # model -> provider map (from config models: each carries its provider)
        model_prov = {}
        try:
            for m in (config.section("models") or []):
                if m.get("id"):
                    model_prov[m["id"]] = m.get("provider", "")
        except Exception:
            pass
        eff_choices = ["none", "low", "medium", "high"]

        def role_row(label, role_key, model_default, effort_default):
            """One role line: [label] [model (provider) combo] [effort combo].
            The model combo lists each model WITH its provider: 'id (provider)'."""
            r = self._settings_rows
            self.settings_grid.attach(Gtk.Label(label=label, xalign=0), 0, r, 1, 1)

            mcur = ovr.get(role_key + ".model", model_default or (models[0] if models else ""))

            mcombo = Gtk.ComboBoxText()
            mcombo.set_size_request(240, -1)
            labels = []
            for mid in (models or ["(aucun)"]):
                pv = model_prov.get(mid, "")
                labels.append("%s (%s)" % (mid, pv) if pv else mid)
                mcombo.append_text(labels[-1])
            msel = 0
            for i, mid in enumerate(models or ["(aucun)"]):
                if mid == mcur:
                    msel = i
                    break
            if models:
                mcombo.set_active(msel)
            self.settings_grid.attach(mcombo, 1, r, 1, 1)

            ecombo = Gtk.ComboBoxText()
            for ev in eff_choices:
                ecombo.append_text(ev)
            ecur = ovr.get(role_key + ".effort", effort_default or "medium")
            esel = eff_choices.index(ecur) if ecur in eff_choices else 2
            ecombo.set_active(esel)
            self.settings_grid.attach(ecombo, 2, r, 1, 1)

            def on_model(cb, key=role_key):
                idx = cb.get_active()
                if idx is None or idx < 0:
                    return
                mid = (models or ["(aucun)"])[idx]
                _set_override(key + ".model", mid)
                pv = model_prov.get(mid)
                if pv:
                    _set_override(key + ".provider", pv)   # keep provider in sync with the model

            mcombo.connect("changed", on_model)
            ecombo.connect("changed", lambda cb, k=role_key: _set_override(k + ".effort", cb.get_active_text()))
            self._settings_rows += 1

        sec("Orchestrateur")
        role_row("Orchestrateur", "roles.orchestrator",
                 cur_model, "medium")

        sec("Workers (modèle / effort)")
        try:
            worker_def = (config.section("roles").get("worker") or {}).get("model", "")
        except Exception:
            worker_def = ""
        for n in range(1, 6):
            wname = "worker_%02d" % n
            role_row("Worker %d" % n, "roles." + wname, worker_def, "low")

        sec("Daemon")
        spin("Avance projet (h)", ovr.get("daemon.idle_hours", 1), 1, 24, 1, "daemon.idle_hours")
        spin("Poll inbox (s)", ovr.get("daemon.inbox_poll", 1.5), 0.5, 30, 0.5, "daemon.inbox_poll")
        spin("Backoff todo (s)", ovr.get("daemon.backoff_s", 60), 10, 600, 10, "daemon.backoff_s")
        spin("Poll serveurs (s)", ovr.get("daemon.server_poll_s", 10), 2, 120, 2, "daemon.server_poll_s")

        sec("Limites")
        spin("Max rounds", ovr.get("limits.max_rounds", 8), 1, 50, 1, "limits.max_rounds")
        spin("Top tools", ovr.get("tools.top_n", 8), 1, 30, 1, "tools.top_n")
        spin("Messages UI max", ovr.get("limits.ui_max_messages", 200), 20, 2000, 20,
             "limits.ui_max_messages")

        hint = Gtk.Label(xalign=0)
        hint.set_markup("<span size='small' color='#8b949e'>Appliqué au prochain tour "
                        "(state/overrides.json)</span>")
        hint.set_margin_top(8)
        self.settings_grid.attach(hint, 0, self._settings_rows, 3, 1)
        self._settings_rows += 1

    def _on_combo(self, cb, key):
        val = cb.get_active_text()
        if val is not None:
            _set_override(key, val)

    def _on_spin(self, sp, key):
        _set_override(key, sp.get_value())

    # ── skills tab ──
    def _read_skills(self):
        """All skills from agent.db -> [(id, title, tags, body)]."""
        try:
            from . import agentdb
            return [(s["id"], s["title"], s["tags"], s["body"]) for s in agentdb.skills_all()]
        except Exception:
            return []

    def _load_skills(self):
        self.skills_store.clear()
        self._skills_cache = {}
        for sid, name, tags, body in self._read_skills():
            self.skills_store.append([int(sid), name, tags or ""])
            self._skills_cache[int(sid)] = (name, tags or "", body or "")

    def _on_skill_selected(self, selection):
        model, it = selection.get_selected()
        if it is None:
            return
        sid = model.get_value(it, 0)
        name, tags, body = self._skills_cache.get(sid, ("", "", ""))
        for c in self.skills_body_box.get_children():
            c.destroy()
        title = Gtk.Label(xalign=0)
        title.set_markup("<b>#%d  %s</b>" % (sid, _esc(name)))
        self.skills_body_box.pack_start(title, False, False, 0)
        if tags:
            tl = Gtk.Label(xalign=0)
            tl.set_markup("<span size='small' color='#8b949e'>%s</span>" % _esc(tags))
            self.skills_body_box.pack_start(tl, False, False, 0)
        self.skills_body_box.pack_start(Gtk.Separator(), False, False, 2)
        self._render_blocks(self.skills_body_box, body)
        self.skills_body_box.show_all()

    # ── send ──
    def _on_send(self, _w):
        text = self.entry.get_text().strip()
        if not text:
            return
        _send(text)
        self.entry.set_text("")
        GLib.idle_add(lambda: self._scroll_bottom(True))   # l'utilisateur envoie -> descendre

    # ── periodic refresh ──
    def _tick(self):
        self._refresh()
        # chrono live : tant qu'un outil tourne (done=False), re-rendre vite pour que
        # la durée monte visiblement, sinon le tick normal (1500 ms) suffit.
        # NB: the Info tab is refreshed by its OWN timer (_tick_info), never here, so a
        # stuck tool call can no longer freeze the Info page (the old bug).
        try:
            d = ui._load()
            if any(c.get("done") is False for c in (d.get("tool_calls") or [])):
                GLib.timeout_add(300, self._tick)
                return False
        except Exception:
            pass
        return True

    def _sig(self, d):
        ms = d.get("messages") or []
        tc = d.get("tool_calls") or []
        lm = ms[-1]["ts"] if ms else 0
        lt = tc[-1]["ts"] if tc else 0
        st = d.get("streaming") or ""
        return "%d:%s:%d:%s:%s:%d" % (len(ms), lm, len(tc), lt,
                                      bool(d.get("reasoning")), len(st))

    def _on_mute_clicked(self, _btn):
        import os as _os
        p = _mute_flag_path()
        try:
            if _os.path.exists(p):
                _os.remove(p)
            else:
                open(p, "w").close()
        except Exception:
            pass
        self._refresh_mute_label()

    def _refresh_mute_label(self):
        muted = _is_muted()
        self.mute_btn.set_label("🔇 coupé" if muted else "🔊 voix")
        self.mute_btn.set_tooltip_text("Couper / rétablir la voix (TTS)")

    def _refresh(self):
        d = _read_ui()
        if not d:
            return
        tok = (d.get("tokens") or {})
        self.tok_label.set_markup(
            "<span color='#5aa0ff'>%s in · %s out</span>"
            % (format(int(tok.get("prompt", 0)), ",").replace(",", " "),
               format(int(tok.get("completion", 0)), ",").replace(",", " ")))

        o = d.get("orchestrator") or {}
        prov = " (%s)" % o["provider"] if o.get("provider") else ""
        self.orch_label.set_markup("<span color='#9aa4b2'>Maya · %s%s</span>"
                                   % (o.get("model", "—"), prov))

        # project loaded line (the active project carries the rules applied to workers)
        project.reload()
        p = project.active()
        if p:
            self.project_label.set_markup("<span color='#c9a227'>project loaded: %s</span>"
                                          % _esc(p.get("name") or p.get("slug")))
        else:
            self.project_label.set_markup("<span color='#8b949e'>no loaded project</span>")

        # active workers + their current task title (a live eye on what each worker does)
        try:
            wk = todo.active()
        except Exception:
            wk = []
        if wk:
            chunks = ["👷 <b>%s</b> · %s" % (_esc(w["worker"]), _esc(w["title"] or "(sans titre)"))
                      for w in wk]
            self.workers_label.set_markup("<span color='#7fd1a0' size='small'>%s</span>"
                                          % " | ".join(chunks))
        else:
            self.workers_label.set_markup("<span color='#8b949e' size='small'>workers: aucune tâche active</span>")
        self._refresh_mute_label()

        srv_sig = json.dumps(d.get("servers") or [])
        if srv_sig != self._srv_sig:
            self._srv_sig = srv_sig
            self._render_servers(d.get("servers") or [])

        sig = self._sig(d)
        if sig != self._last_sig:
            self._last_sig = sig
            self._render_chat(d)

        # activity bar: pulse while the model is thinking, clear otherwise
        thinking = bool(d.get("thinking"))
        if thinking and not self._pulsing:
            self._pulsing = True
            self.progress.set_text("réflexion…")
        elif not thinking and self._pulsing:
            self._pulsing = False
            self.progress.set_fraction(0.0)
            self.progress.set_text("")

    def _tick_progress(self):
        d = _read_ui()
        thinking = bool(d.get("thinking"))
        streaming = (d.get("streaming") or "")
        if thinking or streaming:
            self._pulsing = True
            self.progress.pulse()
            if streaming and streaming != self._last_stream:
                self._last_stream = streaming
                self._render_chat(d)
        elif self._pulsing:
            self._pulsing = False
            self.progress.set_fraction(0.0)
            self.progress.set_text("")
        return True

    def _render_servers(self, servers):
        # two lines: base servers on line1, the LA voice residents (line==2) on line2
        for line in (self.servers_line1, self.servers_line2):
            for c in line.get_children():
                c.destroy()
        if not servers:
            lbl = Gtk.Label()
            lbl.set_markup("<span color='#8b949e' size='small'>serveurs: —</span>")
            self.servers_line1.pack_start(lbl, False, False, 0)
            self.servers_box.show_all()
            return
        for s in servers:
            up = bool(s.get("up"))
            idle = bool(s.get("idle")) and not up   # a sleeping-by-design unit: quiet, not red
            if up:
                color, mark = "#3fb950", "●"
            elif idle:
                color, mark = "#8b949e", "◌"        # hollow ring = veille, not an error
            else:
                color, mark = "#8b949e", "○"
            lbl = Gtk.Label()
            lbl.set_markup("<span color='%s' size='small'>%s %s</span>"
                           % (color, mark, _esc(s.get("name"))))
            target = self.servers_line2 if int(s.get("line", 1) or 1) == 2 else self.servers_line1
            target.pack_start(lbl, False, False, 0)
        self.servers_line2.set_visible(self.servers_line2.get_children() != [])
        self.servers_box.show_all()

    # ── Info tab: GPU / RAM / network / system ──
    def _render_info(self):
        if not hasattr(self, "info_box"):
            return
        for c in self.info_box.get_children():
            c.destroy()
        try:
            from . import board
            sections = board.sections()
        except Exception as e:
            lbl = Gtk.Label(xalign=0)
            lbl.set_markup("<span color='#f85149'>board error: %s</span>" % _esc(str(e)))
            self.info_box.pack_start(lbl, False, False, 0)
            self.info_box.show_all()
            return
        for sec in sections:
            head = Gtk.Label(xalign=0)
            head.set_markup("<span color='#c9a227' weight='bold'>%s %s</span>"
                            % (_esc(sec.get("icon", "")), _esc(sec.get("name", ""))))
            head.set_margin_top(4)
            self.info_box.pack_start(head, False, False, 0)
            grid = Gtk.Grid(column_spacing=12, row_spacing=2)
            grid.set_margin_start(6)
            for i, r in enumerate(sec.get("rows") or []):
                ok = bool(r.get("ok"))
                dot = Gtk.Label(xalign=0)
                dot.set_markup("<span color='%s'>%s</span>"
                               % ("#3fb950" if ok else "#f85149", "●" if ok else "○"))
                grid.attach(dot, 0, i, 1, 1)
                title = Gtk.Label(xalign=0)
                title.set_markup("<span color='#9aa4b2'>%s</span>" % _esc(r.get("title", "")))
                grid.attach(title, 1, i, 1, 1)
                # optional usage bar for ratio rows
                if r.get("kind") == "ratio" and r.get("ratio") is not None:
                    bar = Gtk.ProgressBar()
                    bar.set_size_request(90, -1)
                    bar.set_fraction(min(1.0, max(0.0, float(r["ratio"]))))
                    bar.set_text("")
                    grid.attach(bar, 2, i, 1, 1)
                verdict = Gtk.Label(xalign=1)
                verdict.set_markup("<span color='#e6edf3'>%s</span>" % _esc(r.get("verdict", "")))
                grid.attach(verdict, 3, i, 1, 1)
            self.info_box.pack_start(grid, False, False, 0)
        self.info_box.show_all()

    def _on_page_switch(self, _nb, _page, page_num):
        """On tab switch: refresh Info the instant it is shown; save/restore the chat
        scroll so returning to Discussion keeps the position instead of jumping to top."""
        try:
            chat_idx = self.notebook.page_num(self.chat_scroll)
            info_idx = self.notebook.page_num(self.info_scroll)
            prev = getattr(self, "_cur_page", chat_idx)
            # leaving Discussion -> remember the exact offset now (before GTK hides/resets it)
            if prev == chat_idx and page_num != chat_idx:
                adj = self.chat_scroll.get_vadjustment()
                if adj:
                    self._chat_pos = adj.get_value()
                    self._chat_near_bottom = (
                        adj.get_upper() - adj.get_page_size() - adj.get_value()) < 40
            self._cur_page = page_num
            if page_num == info_idx:
                self._info_at = __import__("time").time()
                self._render_info()
            elif page_num == chat_idx:
                GLib.idle_add(self._restore_chat_scroll)
        except Exception:
            pass
        return False

    def _restore_chat_scroll(self):
        """Put the Discussion view back where the user left it (bottom if they were at it)."""
        adj = self.chat_scroll.get_vadjustment()
        if adj:
            if getattr(self, "_chat_near_bottom", True):
                adj.set_value(adj.get_upper() - adj.get_page_size())
            else:
                adj.set_value(min(self._chat_pos, adj.get_upper() - adj.get_page_size()))
        return False

    def _tick_info(self):
        """Dedicated Info refresh every INFO_MS, only while the Info tab is visible (avoids
        needless nvidia-smi churn). Uses self.info_scroll — the REAL notebook page. The old
        code used info_box.get_parent(), which is the ScrolledWindow's internal viewport, so
        page_num() returned -1 and the Info page never repainted (frozen on startup values)."""
        try:
            if self.notebook.get_current_page() == self.notebook.page_num(self.info_scroll):
                self._info_at = __import__("time").time()
                self._render_info()
        except Exception:
            pass
        return True

    # ── chat bubbles ──
    def _render_chat(self, d):
        for c in self.chat_box.get_children():
            c.destroy()
        items = []
        for c in d.get("tool_calls") or []:
            items.append((c.get("ts", 0), "tool", c))
        for m in d.get("messages") or []:
            items.append((m.get("ts", 0), "msg", m))
        items.sort(key=lambda x: x[0])
        items = items[-200:]

        for idx, (ts, kind, data) in enumerate(items):
            if kind == "tool":
                self._add_tool_bubble(data)
            else:
                self._add_msg_bubble(data, data.get("reasoning") or "")

        # live streaming bubble for the orchestrator reply being written right now
        streaming = (d.get("streaming") or "").strip()
        if streaming:
            self._add_streaming_bubble(streaming)
        # au tout premier rendu la geometrie du ScrolledWindow n'est pas encore
        # calculee (upper=0) : forcer apres stabilisation, sinon le chat s'ouvre en haut.
        if not getattr(self, "_initial_scroll_done", False):
            GLib.timeout_add(150, self._force_bottom_init)
        else:
            GLib.idle_add(self._scroll_bottom)

    def _force_bottom_init(self):
        adj = self.chat_scroll.get_vadjustment()
        if adj:
            adj.set_value(adj.get_upper() - adj.get_page_size())
        self._initial_scroll_done = True
        return False

    def _add_streaming_bubble(self, text):
        outer_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        outer_row.set_halign(Gtk.Align.START)
        bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        bubble.get_style_context().add_class("bubble-orch")
        bubble.set_size_request(120, -1)
        head = Gtk.Label(xalign=0)
        head.set_markup("<span size='small' weight='bold'>Maya</span>")
        bubble.pack_start(head, False, False, 0)
        body = Gtk.Label(xalign=0)
        body.set_line_wrap(True)
        body.set_selectable(True)
        body.set_use_markup(True)
        body.set_markup(_md_to_markup(text))
        bubble.pack_start(body, False, False, 0)
        outer_row.pack_start(bubble, False, False, 0)
        self.chat_box.pack_start(outer_row, False, False, 0)
        self.chat_box.show_all()

    def _add_tool_bubble(self, data):
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        row.set_halign(Gtk.Align.START)
        # heure · emoji · nom clair de l'outil · (durée) · commande brute
        ts = data.get("ts") or 0
        try:
            hh = time.strftime("%H:%M:%S", time.localtime(float(ts))) if ts else ""
        except Exception:
            hh = ""
        dur = data.get("dur")
        live = data.get("done") is False      # running now: chrono counts up from ts
        now = time.time()
        try:
            if live:
                dur_val = now - float(ts or now)      # live elapsed
                dur_s = " (%.1fs…)" % dur_val
            elif dur is not None:
                dur_s = " (%.1fs)" % float(dur)
            else:
                dur_s = ""
        except Exception:
            dur_s = ""
        emoji = data.get("emoji") or "💻"
        tool = data.get("tool") or "outil"
        agent = str(data.get("agent") or "")
        who = "Maya" if agent == "orchestrator" else agent
        head = " ".join(x for x in [emoji + " " + tool, who + dur_s] if x)
        meta = " ".join(x for x in [hh, head] if x)
        lbl = Gtk.Label(xalign=0)
        lbl.set_line_wrap(True)
        lbl.set_selectable(True)
        lbl.set_markup("<span size='small' color='#b3a06a' font_family='monospace'>%s · %s</span>"
                       % (_esc(meta), _esc(str(data.get("command", ""))[:200])))
        row.pack_start(lbl, False, False, 0)
        f = data.get("file")
        if f:
            fl = Gtk.Label(xalign=0)
            fl.set_selectable(True)
            fl.set_markup("<span size='x-small' color='#7c8cff' font_family='monospace'>📄 %s</span>"
                          % _esc(str(f)))
            row.pack_start(fl, False, False, 0)
        self.chat_box.pack_start(row, False, False, 0)
        self.chat_box.show_all()

    def _add_msg_bubble(self, data, reasoning):
        agent = str(data.get("agent", "?"))
        kind = data.get("kind", "msg")
        if agent == "moi" or kind == "from_user":
            cls, align, author = "bubble-me", Gtk.Align.END, "moi"
        elif kind == "worker_report" or agent.startswith("worker"):
            cls, align, author = "bubble-worker", Gtk.Align.START, agent
        elif kind == "to_user" or agent == "orchestrator":
            cls, align, author = "bubble-orch", Gtk.Align.START, "Maya"
        else:
            cls, align, author = "bubble-sys", Gtk.Align.START, agent

        outer_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        outer_row.set_halign(align)
        bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        bubble.get_style_context().add_class(cls)
        bubble.set_size_request(120, -1)

        head = Gtk.Label(xalign=0)
        head.set_markup("<span size='small' weight='bold'>%s</span>" % _esc(author))
        bubble.pack_start(head, False, False, 0)

        self._render_blocks(bubble, data.get("text", ""))

        # reasoning: a plain italic-gray block SEPARATE from the bubble, shown BEFORE the
        # answer (he thinks first, then replies). Left-aligned, no bubble.
        if reasoning:
            r = Gtk.Label(xalign=0)
            r.set_line_wrap(True)
            r.set_selectable(True)
            r.set_justify(Gtk.Justification.LEFT)
            r.set_margin_bottom(2)
            r.set_markup("<span size='small' color='#8b949e' style='italic'>%s</span>"
                         % _esc(reasoning))
            self.chat_box.pack_start(r, False, False, 0)

        outer_row.pack_start(bubble, False, False, 0)
        self.chat_box.pack_start(outer_row, False, False, 0)

        self.chat_box.show_all()

    def _render_blocks(self, bubble, text):
        """Split a message into text runs and pipe-table blocks. Text runs -> markup
        Labels; tables -> a real Gtk.Grid (columns actually aligned, per-cell selectable)."""
        lines = str(text).split("\n")
        buf = []
        i = 0

        def flush():
            if buf:
                lbl = Gtk.Label(xalign=0)
                lbl.set_line_wrap(True)
                lbl.set_selectable(True)
                lbl.set_use_markup(True)
                lbl.set_markup(_md_to_markup("\n".join(buf)))
                bubble.pack_start(lbl, False, False, 0)
                del buf[:]

        while i < len(lines):
            line = lines[i]
            if re.match(r"^\s*\|.*\|\s*$", line):
                # gather the whole table block
                table = []
                while i < len(lines) and re.match(r"^\s*\|.*\|\s*$", lines[i]):
                    table.append(lines[i])
                    i += 1
                flush()
                self._render_table(bubble, table)
                continue
            buf.append(line)
            i += 1
        flush()

    def _render_table(self, bubble, rows):
        # drop the |---|---| separator, split cells
        grid = Gtk.Grid(column_spacing=16, row_spacing=2)
        grid.set_margin_top(2)
        grid.set_margin_bottom(2)
        grid.get_style_context().add_class("md-table")
        r = 0
        for line in rows:
            if re.match(r"^\s*\|[\s:|-]+\|\s*$", line):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            for cidx, cell in enumerate(cells):
                lbl = Gtk.Label(xalign=0)
                lbl.set_selectable(True)
                lbl.set_use_markup(True)
                weight = "bold" if r == 0 else "normal"
                lbl.set_markup("<span weight='%s'>%s</span>"
                               % (weight, _md_inline(cell)))
                grid.attach(lbl, cidx, r, 1, 1)
            r += 1
        bubble.pack_start(grid, False, False, 0)

    def _scroll_bottom(self, force=False):
        """Scroll to the newest message, but only if the user is already near the bottom
        (or force=True). Otherwise leave their scroll position alone."""
        adj = self.chat_scroll.get_vadjustment()
        if not adj:
            return False
        at_bottom = (adj.get_upper() - adj.get_page_size() - adj.get_value()) < 60
        if force or at_bottom:
            adj.set_value(adj.get_upper() - adj.get_page_size())
        return False


def run():
    _apply_dark_theme()
    win = Panel()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    run()
