"""Named arrangements of the subtitles, and keeping them on a connected screen."""
import ctypes
import itertools
import os
import sys
from dataclasses import asdict, replace

from loguru import logger
from PyQt5.QtCore import QObject, QRect, QTimer, pyqtSignal
from PyQt5.QtGui import QGuiApplication

from lingua.overlay import height_for_names, to_place, to_rect
from lingua.settings import LONGEST_NAME, Look, Place, Profile
from voxgo.audio.process_loopback import app_key

GAP = 8
# kind: (look changes, (x, lowest y, width, height, step up for each further source))
KINDS = {
    "gaming": ({"font_size": 18, "background_opacity": 0.7, "seconds": 5.0, "align": "center"},
               (0.32, 0.81, 0.36, 0.17, 0.18)),
    "cinema": ({"font_size": 34, "show_original": False, "align": "center"}, (0.15, 0.80, 0.70, 0.16, 0.18)),
    "communication": ({"font_size": 20, "seconds": 10.0, "align": "left"}, (0.70, 0.79, 0.28, 0.19, 0.2)),
    "custom": ({}, (0.33, 0.78, 0.34, 0.2, 0.21)),
}


def defaults(kind, sources):
    """What a profile of this kind holds for these sources, stacked upwards in their order. The look starts from
    Look(), so a slider moved in another profile does not leak into it."""
    changes, (x, y, width, height, step) = KINDS[kind]
    return {source.id: {"place": Place("", x, max(0.0, y - i * step), width, height, automatic=True),
                        "look": replace(Look(), **changes), "visible": True} for i, source in enumerate(sources)}


def new_look(settings):
    """What a source added now starts with: the look of the layout in use, in the colour the user chose."""
    kind = next((profile.kind for profile in settings.layouts if profile.name == settings.active_layout), "custom")
    return replace(settings.look if kind == "custom" else Look(), **KINDS[kind][0], accent=settings.look.accent)


def _key(path):
    """What a program is known by, also after an update of itself."""
    return app_key(os.path.normcase(path))


def _overlapped(one, other):
    """Whether two stored places overlap and the user wants that. Lingua never does, so not if it picked both."""
    return (not (one.automatic and other.automatic) and one.screen == other.screen
            and (one.x < other.x + other.width and other.x < one.x + one.width
                 and one.y < other.y + other.height and other.y < one.y + one.height))


def _free(rect, others, area):
    """The nearest place that keeps rect on its screen and off the others."""
    width, height = rect.width(), rect.height()
    xs, ys = [rect.x(), area.left(), area.right() + 1 - width], [rect.y(), area.top(), area.bottom() + 1 - height]
    for other in others:
        xs += other.left() - GAP - width, other.right() + 1 + GAP
        ys += other.top() - GAP - height, other.bottom() + 1 + GAP
    free = [moved for moved in (QRect(x, y, width, height) for x in xs for y in ys)
            if area.contains(moved) and not any(moved.intersects(other) for other in others)]
    return min(free, key=lambda moved: (moved.center() - rect.center()).manhattanLength(), default=None)


def _at_edges(rect, area):
    """rect at each edge and corner of its screen."""
    return [QRect(x, y, rect.width(), rect.height())
            for x in (rect.x(), area.left(), area.right() + 1 - rect.width())
            for y in (rect.y(), area.top(), area.bottom() + 1 - rect.height())]


def _untangle(start, areas, wanted, fixed, easy):
    """Move rectangles that cover each other apart. Every order is tried, at most 24 for four overlays, and the one
    that leaves the fewest overlaps, moves the fewest and moves them the shortest way wins. wanted(i, j): this overlap
    may stay. fixed: indices that never move. easy: those that move before any other does."""
    def attempt(order, wishes=start):
        rects = list(start)
        for done, i in enumerate(order):
            rects[i] = wishes[i]
            others = [rects[j] for j in (*fixed, *order[:done]) if not wanted(i, j)]
            if any(rects[i].intersects(other) for other in others):
                # no room at all on a tiny screen: overlapping is better than leaving the screen
                rects[i] = _free(rects[i], others, areas[i]) or rects[i]
        return rects

    def cost(rects):
        overlaps = sum(rects[i].intersects(rects[j]) and not wanted(i, j) for i in range(len(rects)) for j in range(i))
        moved = [i for i, rect in enumerate(rects) if rect != start[i]]
        return overlaps, len(set(moved).difference(easy)), len(moved), sum(
            (rects[i].center() - start[i].center()).manhattanLength() for i in moved)
    orders = list(itertools.permutations(i for i in range(len(start)) if i not in fixed))
    best = min(map(attempt, orders), key=cost)
    if cost(best)[0]:  # what stands in the middle can leave no room on either side, so begin at an edge or corner
        edges = [_at_edges(rect, area) for rect, area in zip(start, areas)]
        best = min([best, *(attempt(order, [edge if i in moved else start[i] for i, edge in enumerate(side)])
                            for order in orders for side in zip(*edges) for moved in (order[:1], order))], key=cost)
    return best


def _screen(place, screens, primary):
    return next((screen for screen in screens if screen.name() == place.screen), primary)


def _taller(rect, height, area):
    """rect with at least this height as far as the screen allows, grown upwards while there is room."""
    if height <= rect.height():
        return rect
    return QRect(rect.x(), max(area.top(), rect.bottom() + 1 - height), rect.width(), height)


def fit(places, screens, primary, locked=(), heights=()):
    """Rectangles for the stored places on the screens there are now. Every one is fully visible, and one that now
    covers another it did not cover before moves. One the user chose only moves off another such one, and those at the
    indices in locked never do. heights: what each one needs at least, 0 for no matter. The places stay as they are."""
    start = [to_rect(place, screens, primary) for place in places]
    chosen = [i for i, place in enumerate(places) if not place.automatic]
    for i, height in enumerate(heights):
        area = _screen(places[i], screens, primary).availableGeometry()
        rect = _taller(start[i], min(height, area.height() // len(places) - GAP), area)
        if not any(rect.intersects(start[j]) and not start[i].intersects(start[j]) for j in {*locked, *chosen} - {i}):
            start[i] = rect  # below a box that stays where it is, a low one is better than one that jumps over it

    def wanted(i, j):
        return _overlapped(places[i], places[j])
    clash = any(start[i].intersects(start[j]) and not wanted(i, j) for i, j in itertools.combinations(chosen, 2))
    return _untangle(start, [_screen(place, screens, primary).availableGeometry() for place in places], wanted,
                     set(locked) if clash else {*locked, *chosen},
                     [i for i in range(len(places)) if i not in chosen])


def _with_room(places, locked, screens, primary):
    """The places again with room for the last one, which is new. Another one moves only if Lingua picked its place,
    it is not locked and nothing else helps."""
    start, last = [to_rect(place, screens, primary) for place in places], len(places) - 1
    areas = [_screen(place, screens, primary) for place in places]
    rects = _untangle(start, [screen.availableGeometry() for screen in areas],
                      lambda i, j: last not in (i, j) and start[i].intersects(start[j]),
                      [i for i in range(last) if locked[i] or not places[i].automatic], [last])
    return [place if rect == old else replace(to_place(rect, screen), automatic=True)
            for place, rect, old, screen in zip(places, rects, start, areas)]


class Layouts(QObject):
    """The profiles live in the settings, so one write keeps them and the overlays in step."""
    changed = pyqtSignal()  # a profile was added, renamed, switched or changed

    def __init__(self, app):
        super().__init__(app)
        self.app, self._front, self._hook, self._callback = app, None, None, None
        self.profiles = app.settings.layouts
        if not self.profiles:  # Custom is what the user has now, the built-ins fill themselves when first used
            self.profiles.extend(Profile(kind.capitalize(), kind) for kind in KINDS)
            if not app.settings.sources:  # a new user; anyone else keeps the arrangement they have
                self.active = "Communication"
        for profile in self.profiles:
            profile.kind = profile.kind if profile.kind in KINDS else "custom"
        if self.active not in [profile.name for profile in self.profiles]:
            self.active = self.profiles[0].name
        self._load(self.get(self.active), app.settings.sources)  # before anything remembers the live state into it
        for overlay in app.overlays.values():
            overlay.refresh()
        self._settle = QTimer(self, singleShot=True, interval=400)  # one update for a burst of screen events
        self._settle.timeout.connect(self.arrange)
        qt = QGuiApplication.instance()
        for screen in qt.screens():
            self._watch_screen(screen)
        qt.screenAdded.connect(self._watch_screen)
        for signal in (qt.screenAdded, qt.screenRemoved, qt.primaryScreenChanged):
            signal.connect(self._settle.start)
        self._raise = QTimer(self, singleShot=True, interval=150)  # a game may put itself on top while it comes forward
        self._raise.timeout.connect(lambda: [overlay.bring_up() for overlay in app.overlays.values()])
        self.arrange()
        self.watch_front()

    @property
    def active(self):
        return self.app.settings.active_layout

    @active.setter
    def active(self, name):
        self.app.settings.active_layout = name

    def _watch_screen(self, screen):
        for signal in (screen.geometryChanged, screen.availableGeometryChanged, screen.logicalDotsPerInchChanged):
            signal.connect(self._settle.start)

    def hotkeys(self) -> dict:
        """{shortcut text: function} to register along with the app's own."""
        return {profile.shortcut: lambda name=profile.name: self.switch(name)
                for profile in self.profiles if profile.shortcut}

    def close(self):
        self._raise.stop()
        self._unhook()

    def get(self, name):
        return next(profile for profile in self.profiles if profile.name == name)

    def remember(self, profile=None):
        """The overlays as they are now belong to the active profile. Removed sources leave every profile."""
        known = {source.id for source in self.app.settings.sources}
        for other in self.profiles:
            other.sources = {key: value for key, value in other.sources.items() if key in known}
        (profile or self.get(self.active)).sources.update({
            source.id: {"place": replace(source.place), "look": replace(source.look), "visible": source.visible}
            for source in self.app.settings.sources})

    def switch(self, name):
        """Applies at once. Capture goes on and the overlays stay."""
        self.remember()
        self.active = name
        self._apply(self.get(name))

    def _fill(self, profile):
        """A profile gives a source it has not seen a place that covers no other overlay of it. In a built-in one that
        is the first free one of its places, with its look, so Gaming does something for a source added later."""
        qt, sources = QGuiApplication, self.app.settings.sources
        screens, primary = qt.screens(), qt.primaryScreen()
        known = [source for source in sources if source.id in profile.sources]
        slots = [] if profile.kind == "custom" else list(defaults(profile.kind, sources).values())
        for i, source in enumerate(sources):
            if source in known:
                continue
            taken = [to_rect(profile.sources[other.id]["place"], screens, primary) for other in known]
            if slots:
                slot = next((slot for slot in slots if not any(
                    to_rect(slot["place"], screens, primary).intersects(rect) for rect in taken)), slots[i])
                slot = {**slot, "visible": source.visible}
            else:
                slot = {"place": replace(source.place), "look": replace(source.look), "visible": source.visible}
            profile.sources[source.id] = slot
            known.append(source)
            if slot["place"].automatic:  # one the user chose elsewhere stays there
                places = _with_room([profile.sources[other.id]["place"] for other in known],
                                    [other.locked for other in known], screens, primary)
                for other, place in zip(known, places):
                    profile.sources[other.id]["place"] = place

    def _load(self, profile, sources):
        """These sources take the profile's place, look and visibility."""
        self._fill(profile)
        for source in sources:
            stored = profile.sources[source.id]
            source.place = replace(stored["place"])
            vars(source.look).update(asdict(stored["look"]))  # an open editor may hold this look
            source.visible = stored["visible"]

    def added(self, source):
        """A new source gets the active built-in profile's look and a free place before anything remembers it. What was
        set in the form stays."""
        accent, original, profile = source.look.accent, source.look.show_original, self.get(self.active)
        source.place.automatic = True
        self.remember()  # the others as they are on the screen now
        del profile.sources[source.id]
        self._load(profile, self.app.settings.sources)
        source.look.accent, source.look.show_original = accent, original
        self.arrange()
        self.app.overlays[source.id].refresh()

    def uncover(self, overlay, others):
        """Move the overlay to the nearest free place if it covers one of these rectangles. They are what the screen
        shows, since a small or missing screen keeps overlays away from their stored places."""
        rect = overlay.geometry()
        if any(rect.intersects(other) for other in others):
            screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
            free = _free(rect, others, screen.availableGeometry())
            if free:
                overlay.make_room(free)
            else:  # only by moving others too, once all of them have their new size
                self._settle.start()

    def _apply(self, profile):
        for overlay in self.app.overlays.values():
            overlay.cancel()  # a drag or quick settings panel belongs to the arrangement it began in
        self._load(profile, self.app.settings.sources)
        for overlay in self.app.overlays.values():
            overlay.refresh()
        self.arrange()
        self.app.window.dashboard.rebuild()
        self._changed()

    def arrange(self):
        """Every overlay again from its stored fractions, on the screens there are now."""
        qt, overlays = QGuiApplication, list(self.app.overlays.values())
        locked = [i for i, item in enumerate(overlays) if item.source.locked]
        for overlay, rect in zip(overlays, fit([item.source.place for item in overlays], qt.screens(), qt.primaryScreen(),
                                               locked, [height_for_names(item.source) for item in overlays])):
            overlay.setGeometry(rect)

    def check_name(self, name, old=""):
        """Why the name cannot be used, or an empty text."""
        name = name.strip()
        if not 1 <= len(name) <= LONGEST_NAME:
            return f"Use 1 to {LONGEST_NAME} characters."
        if any(profile.name.casefold() == name.casefold() and profile.name != old for profile in self.profiles):
            return f"There is already a layout called {name}."
        return ""

    def create(self, name):
        """Starts as the arrangement there is now."""
        profile = Profile(name.strip())
        self.remember(profile)
        self.profiles.append(profile)
        self._changed()

    def rename(self, old, new):
        self.get(old).name = new.strip()
        if self.active == old:
            self.active = new.strip()
        self._changed()

    def duplicate(self, name):
        original, number = self.get(name), 1
        if name == self.active:
            self.remember()
        while True:
            suffix = " copy" + (f" {number}" if number > 1 else "")
            copy = name[:LONGEST_NAME - len(suffix)].rstrip() + suffix
            if not self.check_name(copy):
                break
            number += 1
        self.profiles.insert(self.profiles.index(original) + 1, replace(
            original, name=copy, shortcut="", apps=[],
            sources={key: {**value, "place": replace(value["place"]), "look": replace(value["look"])}
                     for key, value in original.sources.items()}))
        self._changed()

    def delete(self, name):
        if len(self.profiles) < 2:
            raise ValueError("The last layout cannot be deleted")
        profile = self.get(name)
        if name == self.active:
            self.switch(next(other.name for other in self.profiles if other is not profile))
        self.profiles.remove(profile)
        self._forget_front(profile)
        self._changed()

    def save_current(self, name):
        """The arrangement there is now becomes this profile's."""
        self.remember(self.get(name))
        self._changed()

    def reset(self, name):
        profile = self.get(name)
        profile.sources = defaults(profile.kind, self.app.settings.sources)
        if name == self.active:
            self._apply(profile)
        else:
            self._changed()

    def set_shortcut(self, name, shortcut):
        self.get(name).shortcut = shortcut

    def add_app(self, name, path):
        """A program belongs to one profile at most, so it is clear which one it brings."""
        key = _key(path)
        for profile in self.profiles:
            if profile.name != name:
                self._forget_front(profile, path)
            profile.apps = [app for app in profile.apps if _key(app) != key]
        self.get(name).apps.append(path)
        self._changed()

    def remove_app(self, name, path):
        self.get(name).apps.remove(path)
        self._forget_front(self.get(name), path)
        self._changed()

    def _forget_front(self, profile, path=None):
        """A removed program or profile no longer holds back the next time that program comes to the front."""
        if self._front and self._front[1] is profile and (path is None or self._front[0] == _key(path)):
            self._front = None

    def _changed(self):
        self.watch_front()
        self.app.set_hotkeys()
        self.app.save()
        self.changed.emit()

    def foreground(self, path):
        """A program came to the front. Its profile is applied once, so a manual switch afterwards stays until
        another program with a profile comes to the front, or this one now brings a different profile."""
        key = _key(path)
        profile = next((profile for profile in self.profiles if key in map(_key, profile.apps)), None)
        if profile and (key, profile) != self._front:
            self._front = key, profile
            if profile.name != self.active:
                self.switch(profile.name)

    def _unhook(self):
        if self._hook and ctypes.windll.user32.UnhookWinEvent(self._hook):
            self._hook = self._callback = None  # only now Windows no longer calls it
        elif self._hook:
            logger.warning("the foreground hook could not be removed")

    def _came_to_front(self, path):
        """Another window came to the front. path: its program, "" when Windows does not tell."""
        self.foreground(path)
        self._raise.start()  # above it, if it is always on top too. Once, so nothing fights

    def watch_front(self):
        """The Windows foreground event, and none at all while no subtitles are shown and no profile has a program."""
        wanted = (any(profile.apps for profile in self.profiles)
                  or any(overlay.isVisible() for overlay in self.app.overlays.values()))
        if sys.platform != "win32" or wanted == bool(self._hook):
            return
        if not wanted:
            return self._unhook()
        from ctypes import wintypes

        from voxgo.audio.process_loopback import process_identity
        user = ctypes.windll.user32

        def came_to_front(hook, event, window, *_):
            path = ""
            if any(profile.apps for profile in self.profiles):  # or nobody needs to know which program it is
                pid = wintypes.DWORD()
                user.GetWindowThreadProcessId(window, ctypes.byref(pid))
                identity = process_identity(pid.value)
                path = identity["path"] if identity else ""
            QTimer.singleShot(0, lambda: self._came_to_front(path))  # later, so Qt is not entered from inside the hook
        kind = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
                                  wintypes.DWORD, wintypes.DWORD)
        user.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, kind, wintypes.DWORD,
                                         wintypes.DWORD, wintypes.DWORD]
        user.SetWinEventHook.restype = wintypes.HANDLE
        user.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        callback = kind(came_to_front)
        # EVENT_SYSTEM_FOREGROUND, out of context so nothing runs inside other programs, and not for Lingua itself
        self._hook = user.SetWinEventHook(3, 3, None, callback, 0, 0, 0 | 2)
        if self._hook:
            self._callback = callback  # kept, or Windows would call freed memory
        else:
            logger.warning("the foreground hook could not be set, so apps can cover the subtitles")
