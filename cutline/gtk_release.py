"""Let go of a destroyed GTK window, so that its memory comes back.

GTK 4's ``Gtk.Window.destroy()`` only takes the window off the toplevel list. Nothing is
disposed until the last reference goes, and in a PyGObject program it never goes: a handler
connected to a child widget holds a bound method of the window, GTK holds the handler, the
window holds the child, and Python's collector cannot follow a cycle that runs through a
GObject something else still refers to. So a "destroyed" window keeps its whole widget tree,
about 29 MB for Cutline's, for the life of the process. One window per run never shows it. A
test suite that builds a window per test does (cutline#77).

``release()`` takes the trees down from the top, which is what GTK 3's destroy did:

1. the window is disposed, which destroys its own handlers and lets go of its children; a child
   nothing else refers to is finalized by GTK there and then, and so on down;
2. the action groups are emptied, since an action is not a widget and nothing else reaches it;
3. the attributes that refer to widgets are deleted, so that GTK finalizes those widgets too, each
   in its own time and once;
4. what is alive after that has no parent and is held from below: a handler on one of its own
   children refers to it, or to its owner. Those are disposed in turn, parents before children,
   but NOT libadwaita's widgets. A forced dispose is always followed by the real one. GTK's own
   widgets are built for that (it is what GTK 3's destroy did to every one of them); libadwaita
   1.7's are not all: an Adw.ToastOverlay that has shown a toast corrupts the heap the second
   time, an Adw.Dialog never presented frees itself under its wrapper, an Adw.ComboRow prints
   criticals. So a libadwaita widget below a root is never disposed from here, nor is a class
   built on one; it is only let go of.

The roots are the exception to that, and it is measured, not promised by libadwaita: the window
(an Adw.ApplicationWindow) and a window the workspace keeps (New Document, an Adw.Window) are
disposed in step 1, since nothing else starts the teardown, and again when their last reference
goes. tests/test_gui.py does that to a window in every test and has run clean with every GLib
critical trapped.

After that no C closure refers to the window's Python objects and the collector frees them.
"""
import gc
import sys
import weakref

from gi.repository import Adw, Gio, GObject, Gtk

# GTK widgets that print criticals when disposed a second time (GTK 4.18). Never forced.
_DISPOSED_ONCE = ('GtkColumnView', 'GtkListView', 'GtkGridView')


def _forced(widget):
    """Whether a forced dispose is used on this widget: on GTK's own and on classes built on them,
    never on libadwaita's or on a class built on one (the module's notes say why). A class defined
    in Python has a type name of its own, so every type the widget is an instance of is looked at."""
    names = [cls.__gtype__.name for cls in type(widget).__mro__ if hasattr(cls, '__gtype__')]
    return not any(name.startswith('Adw') or name in _DISPOSED_ONCE for name in names)


def _tree(widget, out):
    out.append(widget)
    child = widget.get_first_child()
    while child is not None:
        _tree(child, out)
        child = child.get_next_sibling()
    return out


def _is(widget, others):
    return any(widget is other for other in others)


def _dialog_contents(widgets):
    """The child of each libadwaita dialog among ``widgets``. NOTHING HERE MAY ASK ONE FOR ITS PARENT.
    Until a dialog is presented, its child sits in a container the dialog keeps on a floating
    reference alone. PyGObject takes a floating reference for the wrapper it makes, so asking for
    that parent hands the dialog's only reference to Python, and when the wrapper goes the container
    is freed under the dialog: its dispose then reads freed memory ("gtk_widget_get_parent: assertion
    'GTK_IS_WIDGET (widget)' failed", libadwaita 1.7.6). Ten lines reproduce it with no Cutline code:
    a dialog, set_child, get_parent on the child, drop the result, drop the dialog."""
    return [child for widget in widgets if isinstance(widget, Adw.Dialog)
            if (child := widget.get_child()) is not None]


def _top(widget, contents):
    while not _is(widget, contents) and (parent := widget.get_parent()) is not None:
        widget = parent
    return widget


def _widgets_in(value):
    if isinstance(value, dict):
        value = list(value.values())
    return [item for item in (value if isinstance(value, (list, tuple, set)) else (value,))
            if isinstance(item, Gtk.Widget)]


def _keepers(holders):
    """The holders, and the objects of this package they keep that keep widgets of their own: the
    Library, the Glossary, a panel's object. Left out, such an object's widgets outlive the window,
    and a timer one of them had running (a search box waits before it reports) fires into a
    workspace whose widgets are gone."""
    found = list(holders)
    for holder in holders:
        for value in list(vars(holder).values()):
            if (not isinstance(value, GObject.Object) and type(value).__module__.startswith(__package__ + '.')
                    and hasattr(value, '__dict__') and not _is(value, found)
                    and any(_widgets_in(item) for item in vars(value).values())):
                found.append(value)
    return found


def _owned(holders):
    """The widgets and the action groups the holders' attributes refer to, one container deep."""
    widgets, groups = [], []
    for holder in holders:
        for value in vars(holder).values():
            widgets += _widgets_in(value)
            if isinstance(value, Gio.SimpleActionGroup):
                groups.append(value)
    return widgets, groups


def _forget(holders):
    """Delete the attributes that refer to widgets. The rest stays: a handler that a signal sets off
    while the widgets go still finds the object's flags and its data."""
    for holder in holders:
        attributes = vars(holder)
        for name in [name for name, value in attributes.items() if _widgets_in(value)]:
            del attributes[name]


def _roots(window, widgets, contents):
    """The window, and the top of every other tree a held widget is in: a dialog built before its
    first showing (its child is the top of what is in it), a window of the workspace's own. Another
    window of the application is not one."""
    roots = [window]
    for widget in widgets:
        top = _top(widget, contents)
        if _is(top, roots):
            continue
        if isinstance(top, Gtk.Window) and top.get_application() is not None:
            continue
        roots.append(top)
    return roots


def _dispose(widget):
    controllers = widget.observe_controllers()
    for index in range(controllers.get_n_items()):
        # A widget keeps its controllers past its own dispose, and their handlers with them.
        GObject.signal_handlers_destroy(controllers.get_item(index))
    del controllers
    widget.run_dispose()


def _sweep(held, done, contents):
    """Dispose, in tree order, what is still alive and has lost its parent, if it is ours to dispose.
    ``held`` is weak references to the wrappers: a live one is a widget Python still holds. ``done``
    is what has been disposed already: no widget is disposed from here twice. A dialog's child is
    the dialog's to dispose, and is never asked for its parent."""
    forced = 0
    for ref in held:
        widget = ref()
        if (widget is not None and widget not in done and not _is(widget, contents)
                and widget.get_parent() is None and _forced(widget)):
            _dispose(widget)
            forced += 1
    return forced


class _Quiet:
    """While the widgets go, a signal can set off a handler that asks the window or the workspace for
    a widget release() has just deleted from it. That AttributeError is not an error, and it is not
    only noise: PyGObject reports a handler's exception with PyErr_Print, which also STORES it in
    sys.last_exc. A stored exception keeps its traceback, the traceback its frames, and the frames
    the window, so one such line kept every destroyed window alive. Inside this block that one
    exception is dropped, any other is reported as before, and what sys had stored is put back."""

    _STORED = ('last_exc', 'last_type', 'last_value', 'last_traceback')

    def __init__(self, holders):
        self.holders = holders

    def __enter__(self):
        self.hook = sys.excepthook
        self.stored = {name: getattr(sys, name) for name in self._STORED if hasattr(sys, name)}
        sys.excepthook = self.report
        return self

    def report(self, kind, value, traceback):
        if isinstance(value, AttributeError) and _is(getattr(value, 'obj', None), self.holders):
            return
        self.hook(kind, value, traceback)

    def __exit__(self, *_exc):
        sys.excepthook = self.hook
        for name in self._STORED:
            if name in self.stored:
                setattr(sys, name, self.stored[name])
            elif hasattr(sys, name):
                delattr(sys, name)
        return False


def release(window, *holders):
    """Destroy ``window`` and free it, with what it and the ``holders`` (plain objects that keep
    widgets for it, such as the Design workspace) refer to. Their attributes that refer to widgets
    are deleted. Returns how many widgets it disposed itself."""
    holders = _keepers((window, *holders))
    widgets, groups = _owned(holders)
    contents = _dialog_contents(widgets)
    roots = _roots(window, widgets, contents)
    held = [weakref.ref(widget) for root in roots for widget in _tree(root, [])]
    done = weakref.WeakSet()
    with _Quiet(holders):
        for root in roots:
            if isinstance(root, Gtk.Window):
                Gtk.Window.destroy(root)
                root.run_dispose()
                done.add(root)
        for group in groups:
            for name in group.list_actions():
                group.remove_action(name)
        del widgets, groups, roots, root
        _forget(holders)
        forced = _sweep(held, done, contents)
        del contents
    # Nothing in C refers to the released Python objects now. Collect here what is already
    # unreachable, the widgets' wrappers and the cycles among them, so that their memory comes back
    # at once and not whenever. The window and the holders are still referred to by the caller: they
    # go at the first collection after it lets go of them.
    gc.collect()
    return forced
