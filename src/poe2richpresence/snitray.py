"""StatusNotifierItem (SNI) + dbusmenu D-Bus server, spoken directly with Gio.

libayatana-appindicator (what pystray falls back to) never registers with
waybar's watcher on some setups, so --tray implements the wire protocol
itself: own a StatusNotifierItem name, export the item properties and a
com.canonical.dbusmenu tree, then register with the session watcher.
"""

import os

from gi.repository import Gio, GLib

SNI_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/Menu"

NODES_XML = """<node>
 <interface name='org.kde.StatusNotifierItem'>
  <property name='Category' type='s' access='read'/>
  <property name='Id' type='s' access='read'/>
  <property name='Title' type='s' access='read'/>
  <property name='Status' type='s' access='read'/>
  <property name='IconName' type='s' access='read'/>
  <property name='IconPixmap' type='a(iiay)' access='read'/>
  <property name='IconThemePath' type='s' access='read'/>
  <property name='AttentionIconName' type='s' access='read'/>
  <property name='AttentionIconPixmap' type='a(iiay)' access='read'/>
  <property name='OverlayIconName' type='s' access='read'/>
  <property name='OverlayIconPixmap' type='a(iiay)' access='read'/>
  <property name='AttentionMovieName' type='s' access='read'/>
  <property name='ItemIsMenu' type='b' access='read'/>
  <property name='Menu' type='o' access='read'/>
  <property name='WindowId' type='i' access='read'/>
 </interface>
 <interface name='com.canonical.dbusmenu'>
   <method name='GetLayout'>
   <arg type='i' name='parentId' direction='in'/>
   <arg type='i' name='recursionDepth' direction='in'/>
   <arg type='as' name='propertyNames' direction='in'/>
   <arg type='u' name='revision' direction='out'/>
   <arg type='(ia{sv}av)' name='layout' direction='out'/>
  </method>
  <method name='GetGroupProperties'>
   <arg type='ai' name='ids' direction='in'/>
   <arg type='as' name='propertyNames' direction='in'/>
   <arg type='a(ia{sv})' name='properties' direction='out'/>
  </method>
  <method name='Event'>
   <arg type='i' name='id' direction='in'/>
   <arg type='s' name='eventId' direction='in'/>
   <arg type='v' name='data' direction='in'/>
   <arg type='u' name='timestamp' direction='in'/>
  </method>
  <method name='EventGroup'>
   <arg type='a(isvu)' name='events' direction='in'/>
   <arg type='ai' name='idErrors' direction='out'/>
  </method>
  <method name='AboutToShow'>
   <arg type='i' name='id' direction='in'/>
   <arg type='b' name='needUpdate' direction='out'/>
  </method>
  <method name='AboutToShowGroup'>
   <arg type='ai' name='ids' direction='in'/>
   <arg type='ai' name='updatesNeeded' direction='out'/>
   <arg type='ai' name='idErrors' direction='out'/>
  </method>
  <method name='AboutShown'>
   <arg type='u' name='cookie' direction='in'/>
  </method>
  <signal name='LayoutUpdated'>
   <arg type='u' name='revision'/>
   <arg type='i' name='parent'/>
  </signal>
  <signal name='ItemsPropertiesUpdated'>
   <arg type='a(ia{sv})' name='updatedProps'/>
   <arg type='a(ias)' name='removedProps'/>
  </signal>
  <property name='Version' type='u' access='read'/>
  <property name='Status' type='s' access='read'/>
  <property name='TextDirection' type='s' access='read'/>
 </interface>
</node>"""


def wrap(type_string, *values):
    """Build a compound variant; PyGObject cannot nest prebuilt variants."""
    builder = GLib.VariantBuilder.new(GLib.VariantType(type_string))
    for value in values:
        builder.add_value(value)
    return builder.end()


def find_node(nodes, wanted_id):
    for node in nodes:
        if node["id"] == wanted_id:
            return node
        found = find_node(node.get("children") or [], wanted_id)
        if found:
            return found
    return None


class SnTray:
    """Exported tray item; `model()` returns the menu tree as node dicts."""

    def __init__(self, title, pixmap, model):
        self._title = title
        self._pixmap = pixmap  # (width, height, bytes) or None
        self._model = model  # callable -> list of node dicts
        self._revision = 0
        self._registered = False
        self._loop = GLib.MainLoop()
        self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._name = f"org.freedesktop.StatusNotifierItem-{os.getpid()}-1"

        interfaces = {
            interface.name: interface
            for interface in Gio.DBusNodeInfo.new_for_xml(NODES_XML).interfaces
        }
        for path, interface in (
            (ITEM_PATH, interfaces[SNI_IFACE]),
            (MENU_PATH, interfaces[MENU_IFACE]),
        ):
            self._conn.register_object(
                path, interface, self._method, self._get_property, self._set_property
            )
        Gio.bus_own_name_on_connection(
            self._conn, self._name, Gio.BusNameOwnerFlags.NONE, self._on_own_name, None
        )

    # -- D-Bus server side -------------------------------------------------
    def _on_own_name(self, conn, name, *rest):
        for arg in rest:
            if isinstance(arg, GLib.Error):
                print("Tray name not owned:", arg.message, flush=True)
                return
        self._register_with_watcher()

    def _register_with_watcher(self):
        # Async: a sync call would block the main loop, so incoming calls from
        # the watcher (it reads our properties right away) would time out.
        def done(conn, result, data):
            try:
                conn.call_finish(result)
            except GLib.Error as error:
                print("Watcher not ready, retrying:", error.message, flush=True)
                GLib.timeout_add_seconds(5, self._retry_watcher)
                return
            self._registered = True
            print("Tray registered with the session watcher.", flush=True)

        self._conn.call(
            WATCHER,
            WATCHER_PATH,
            WATCHER,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self._name,)),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            Gio.Cancellable(),
            done,
            None,
        )

    def _retry_watcher(self):
        self._register_with_watcher()
        return not self._registered

    def _method(self, conn, sender, path, iface, method, params, invocation):
        if iface != MENU_IFACE:
            invocation.return_value(None)
            return None
        args = tuple(params.unpack() if params else ())
        if method == "GetLayout":
            parent = args[0] if args else 0
            depth = args[1] if len(args) > 1 else -1
            nodes = self._model()
            if parent:
                nodes = (find_node(nodes, parent) or {}).get("children") or []
            layout = self._root_layout(parent, nodes, depth)
            invocation.return_value(
                wrap("(u(ia{sv}av))", GLib.Variant("u", self._revision), layout)
            )
        elif method == "GetGroupProperties":
            model = self._model()
            entries = wrap(
                "a(ia{sv})",
                *(
                    GLib.Variant(
                        "(ia{sv})", (item_id, self._props(find_node(model, item_id)))
                    )
                    for item_id in (args[0] if args else [])
                    if find_node(model, item_id) is not None
                ),
            )
            invocation.return_value(wrap("(a(ia{sv}))", entries))
        elif method == "Event":
            action = (find_node(self._model(), args[0]) or {}).get("action")
            if action:
                self._run_action(action)
            invocation.return_value(None)
        elif method == "EventGroup":
            # waybar batches menu activations here, not via Event.
            model = self._model()
            errors = []
            fired = False
            for event in args[0] if args else []:
                node = find_node(model, event[0])
                if node is None:
                    errors.append(event[0])
                    continue
                if node.get("action"):
                    self._run_action(node["action"])
                    fired = True
            if fired:
                self.refresh()
            invocation.return_value(
                wrap(
                    "(ai)",
                    wrap("ai", *(GLib.Variant("i", item_id) for item_id in errors)),
                )
            )
        elif method == "AboutToShow":
            # Always report "layout changed": hosts that cache the menu refetch
            # on open this way.
            invocation.return_value(GLib.Variant("(b)", (True,)))
        elif method == "AboutToShowGroup":
            item_ids = [
                GLib.Variant("i", item_id) for item_id in (args[0] if args else [])
            ]
            invocation.return_value(wrap("(aiai)", wrap("ai", *item_ids), wrap("ai")))
        else:  # AboutShown and friends
            invocation.return_value(None)
        return None

    def _run_action(self, action):
        try:
            action()
        except Exception as error:  # never drop the reply
            print("Menu action failed:", repr(error), flush=True)

    def _get_property(self, conn, sender, path, iface, name):
        if iface == MENU_IFACE:
            value = {
                "Version": GLib.Variant("u", 3),
                "Status": GLib.Variant("s", "normal"),
                "TextDirection": GLib.Variant("s", "ltr"),
            }[name]
        elif iface == SNI_IFACE and path == ITEM_PATH:
            value = {
                "Category": GLib.Variant("s", "ApplicationStatus"),
                "Id": GLib.Variant("s", "poe2richpresence"),
                "Title": GLib.Variant("s", self._title),
                "Status": GLib.Variant("s", "Active"),
                "IconName": GLib.Variant("s", "poe2richpresence"),
                "IconPixmap": GLib.Variant(
                    "a(iiay)", [self._pixmap] if self._pixmap else []
                ),
                "IconThemePath": GLib.Variant("s", ""),
                "AttentionIconName": GLib.Variant("s", ""),
                "AttentionIconPixmap": GLib.Variant("a(iiay)", []),
                "OverlayIconName": GLib.Variant("s", ""),
                "OverlayIconPixmap": GLib.Variant("a(iiay)", []),
                "AttentionMovieName": GLib.Variant("s", ""),
                "ItemIsMenu": GLib.Variant("b", True),
                "Menu": GLib.Variant("o", MENU_PATH),
                "WindowId": GLib.Variant("i", 0),
            }[name]
        else:
            raise KeyError(name)
        return value

    def _set_property(self, conn, sender, path, iface, name, value):
        return None

    # -- menu tree ---------------------------------------------------------
    def _props(self, node):
        """a{sv} property dict; values must be GLib.Variant objects."""
        props = {
            "label": GLib.Variant("s", node["label"]),
            "enabled": GLib.Variant("b", node.get("enabled", True)),
            "visible": GLib.Variant("b", True),
        }
        if node.get("toggle"):
            props["toggle-type"] = GLib.Variant("s", node["toggle"])
            props["toggle-state"] = GLib.Variant("i", 1 if node.get("checked") else 0)
        if node.get("children") is not None:
            props["children-display"] = GLib.Variant("s", "submenu")
        return props

    def _layout(self, nodes, depth):
        """One dbusmenu layout node per model node; -1 means unlimited depth."""
        children = []
        if depth != 0:
            for node in nodes:
                kids = self._layout(node.get("children") or [], depth - 1)
                children.append(
                    GLib.Variant("(ia{sv}av)", (node["id"], self._props(node), kids))
                )
        return children

    def _root_layout(self, parent, nodes, depth):
        root = {
            "label": GLib.Variant("s", ""),
            "enabled": GLib.Variant("b", True),
            "visible": GLib.Variant("b", True),
        }
        return GLib.Variant("(ia{sv}av)", (parent, root, self._layout(nodes, depth)))

    def refresh(self):
        """Announce menu changes the way libdbusmenu clients parse them:
        ItemsPropertiesUpdated carries the new properties per item so hosts
        update the menu in place; clients silently drop signals whose
        signature does not match, so both forms below matter."""
        self._revision += 1
        updated = []

        def walk(node):
            updated.append((node["id"], self._props(node)))
            for child in node.get("children") or []:
                walk(child)

        for node in self._model():
            walk(node)
        self._conn.emit_signal(
            None,
            MENU_PATH,
            MENU_IFACE,
            "ItemsPropertiesUpdated",
            GLib.Variant("(a(ia{sv})a(ias))", (updated, ())),
        )
        self._conn.emit_signal(
            None,
            MENU_PATH,
            MENU_IFACE,
            "LayoutUpdated",
            GLib.Variant("(ui)", (self._revision, -1)),
        )

    def run(self):
        self._loop.run()

    def stop(self):
        self._loop.quit()
