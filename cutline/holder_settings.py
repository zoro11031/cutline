"""Keep the two tool holders' edits independent in a desktop session."""

from dataclasses import replace


def for_holder(settings, holder):
    return replace(settings, holder=holder, depth=settings.depth if holder == 1 else None)


class HolderSettings:
    def __init__(self):
        self.active = 1
        self.drafts = {}

    def switch(self, holder, preset, settings):
        if holder == self.active:
            return None
        self.drafts[self.active] = preset, for_holder(settings, self.active)
        self.active = holder
        return self.drafts.get(holder, (preset, for_holder(settings, holder)))

    def forget(self, name):
        """Drop unsaved holder edits made to a preset that was just removed."""
        self.drafts = {slot: (preset, settings) for slot, (preset, settings) in self.drafts.items()
                       if preset.name != name}

    def profiles(self, preset, settings):
        profiles = {slot: self.drafts.get(slot, (preset, for_holder(settings, slot))) for slot in (1, 2)}
        profiles[self.active] = preset, for_holder(settings, self.active)
        return profiles


class KerfState:
    """Each tool holder's kerf in a desktop session.

    A holder cuts with its blade's kerf (config.blade_kerf, by the blade chosen or
    detected) unless it has an override. An override is typed in Cut Settings, or taken
    from a document that says its kerf applies to output; a document's goes when other
    artwork replaces the document, a typed one stays for the session.
    """

    def __init__(self):
        from . import kerf
        self.override = {1: None, 2: None}          # mm; None is the blade's kerf
        self.from_document = {1: "", 2: ""}         # the document an override came from
        self.join, self.limit = kerf.DEFAULT_JOIN, kerf.DEFAULT_LIMIT
        self.document = None                        # (name, kerf) of the artwork last taken

    def take(self, asked, name):
        """Artwork arrived, asking for `asked` (width mm, join, limit) or nothing. Returns
        what to tell the operator, or "". The same document sent again changes nothing."""
        from . import kerf
        key = (name, tuple(asked)) if asked else None
        if key == self.document:
            return ""
        if self.document is not None:
            for holder in (1, 2):
                if self.from_document[holder]:
                    self.override[holder], self.from_document[holder] = None, ""
            self.join, self.limit = kerf.DEFAULT_JOIN, kerf.DEFAULT_LIMIT
        self.document = key
        if not asked:
            return ""
        width, self.join, self.limit = asked
        replaced = sorted({f"{value:g} mm" for value in self.override.values() if value is not None and value != width})
        for holder in (1, 2):
            self.override[holder], self.from_document[holder] = float(width), name
        return (f"{name} asks for a kerf of {width:g} mm: it is set as the kerf override of both tool holders"
                + (f", in place of {' and '.join(replaced)}" if replaced else "") + ".")

    def set(self, holder, width_mm):
        self.override[holder], self.from_document[holder] = width_mm, ""

    def settings(self, table, selection=None, codes=()):
        """{holder: kerf.Setting} for job.build, for the holders that have a kerf."""
        from . import kerf, tooling
        out = {}
        for holder in (1, 2):
            width, source = self.override[holder], "this tool holder's override"
            if width is not None and self.from_document[holder]:
                source = f"from {self.from_document[holder]}"
            if width is None:
                width, blade = tooling.blade_kerf(holder, table, selection, codes)
                source = f"the {blade}'s"
                if width is None and table:
                    # Blades have a kerf saved and this holder's blade cannot be told: the job says so.
                    out[holder] = kerf.Setting(note=f"No kerf compensation on Tool Holder {holder}: " + (
                        f"{blade}." if blade else
                        "its blade is not known. Choose the blade in Cut Settings, or set Kerf (mm)."))
            if width:
                out[holder] = kerf.Setting(width, self.join, self.limit, source)
        return out

    def note(self, holder, table, selection=None, codes=()):
        """One line under the Kerf field: where this holder's kerf comes from."""
        from . import tooling
        width = self.override[holder]
        if width is not None:
            if self.from_document[holder]:
                return f"From {self.from_document[holder]}."
            return "Set for this tool holder." if width else "No kerf compensation for this tool holder."
        if not any(table.values()):
            return ""   # no blade has a kerf: nothing is compensated, and nothing to say
        width, blade = tooling.blade_kerf(holder, table, selection, codes)
        if width is None:
            return f"{blade or 'Blade not known'}: no kerf is applied."
        return f"{blade}: {width:g} mm." if width else f"{blade}: no kerf set."
