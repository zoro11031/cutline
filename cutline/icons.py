"""Cutline's icons as data: the Craft apps' icons (VectorCraft's own and the Lucide
icons VectorCraft uses), kept as the SVG elements they are drawn from on a 24-unit
grid and flattened once into the polylines and polygons both frontends draw. No
image files and no SVG renderer. icons-NOTICE.txt says where each came from and
carries the licences.
"""

from dataclasses import dataclass
import xml.etree.ElementTree as ET

from .importer import _shape_subpaths, apply, parse_transform

# Chord tolerance in grid units: 0.02 of 24 keeps curves smooth even drawn at 48 px.
TOLERANCE = 0.02

# key: (source file, default stroke width, viewBox, "fill|stroke" defaults, elements)
SOURCES = {
    'select': ('dc-arrow-fill.svg', 2.0, '0 0 24 24', 'black|none',
        '<path d="M6 3 L6 19 L10 15 L13 21 L15.5 20 L12.6 14 L18 14 Z" fill="currentColor"/>'),
    'point_edit': ('dc-direct.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M6 3 L6 19 L10 15 L13 21 L15.5 20 L12.6 14 L18 14 Z" fill="none"/>'),
    'transform': ('dc-free-transform.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect x="5" y="5" width="14" height="14"/><rect x="3" y="3" width="4" height="4" fill="currentColor"/><rect x="17" y="17" width="4" height="4" fill="currentColor"/><path d="M14 10l6-6M20 8V4h-4"/>'),
    'rotate': ('dc-rotate.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect transform="rotate(-30 6 18)" x="6" y="10" width="11" height="8"/><circle cx="6" cy="18" r="1.5"/><path d="M19 10.5A15 15 0 0 0 13.5 5"/><path d="M14.56 7.27 13.5 5l2.49-.22"/>'),
    'scale': ('dc-scale.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect x="4" y="13" width="7" height="7"/><rect x="4" y="4" width="16" height="16"/><path d="M12 12l5-5M13.5 7H17v3.5"/>'),
    'rectangle': ('dc-rect.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect x="4" y="5" width="16" height="14"/>'),
    'rounded_rectangle': ('dc-rounded-rect.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect rx="4" x="4" y="5" width="16" height="14"/>'),
    'ellipse': ('dc-ellipse.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<ellipse cx="12" cy="12" rx="8" ry="6.5"/>'),
    'regular_polygon': ('dc-polygon.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M12 3.5 L19.5 8 L19.5 16 L12 20.5 L4.5 16 L4.5 8 Z"/>'),
    'line': ('dc-line.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M5 19 L19 5"/>'),
    'polygon': ('pen-tool.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M15.707 21.293a1 1 0 0 1-1.414 0l-1.586-1.586a1 1 0 0 1 0-1.414l5.586-5.586a1 1 0 0 1 1.414 0l1.586 1.586a1 1 0 0 1 0 1.414z"/><path d="m18 13-1.375-6.874a1 1 0 0 0-.746-.776L3.235 2.028a1 1 0 0 0-1.207 1.207L5.35 15.879a1 1 0 0 0 .776.746L13 18"/><path d="m2.3 2.3 7.286 7.286"/><circle cx="11" cy="11" r="2"/>'),
    'curve': ('spline.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><path d="M5 17A12 12 0 0 1 17 5"/>'),
    'arc': ('dc-arc.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M5 19 C5 10 10 5 19 5"/>'),
    'freehand': ('pencil.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/>'),
    'smooth_freehand': ('dc-smooth.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M3 17 C7 7 10 17 14 9 S19 8 21 7"/><path d="M5 20h10"/>'),
    'type': ('dc-type.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M5 6.5v-2h14v2M12 4.5v15"/>'),
    'knife': ('dc-knife.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M4 20 L16 8 L20 4 L18 10 L8 20 Z"/>'),
    'eraser': ('eraser.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M21 21H8a2 2 0 0 1-1.42-.587l-3.994-3.999a2 2 0 0 1 0-2.828l10-10a2 2 0 0 1 2.829 0l5.999 6a2 2 0 0 1 0 2.828L12.834 21"/><path d="m5.082 11.09 8.828 8.828"/>'),
    'eyedropper': ('pipette.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m12 9-8.414 8.414A2 2 0 0 0 3 18.828v1.344a2 2 0 0 1-.586 1.414A2 2 0 0 1 3.828 21h1.344a2 2 0 0 0 1.414-.586L15 12"/><path d="m18 9 .4.4a1 1 0 1 1-3 3l-3.8-3.8a1 1 0 1 1 3-3l.4.4 3.4-3.4a1 1 0 1 1 3 3z"/><path d="m2 22 .414-.414"/>'),
    'measure': ('dc-measure.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M3 17 L17 3 L21 7 L7 21 Z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>'),
    'hand': ('hand.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M18 11V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2a2 2 0 0 0-2 2v2"/><path d="M10 10.5V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>'),
    'zoom': ('zoom-in.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>'),
    'layer': ('layers.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12"/><path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17"/>'),
    'new_layer': ('dc-new-sublayer.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect x="3" y="3" width="18" height="4.5" stroke-width="1.25"/><path d="M6 7.5V16H10" stroke-width="1.25"/><rect x="10" y="11" width="11" height="10" stroke-width="1.25"/><path d="M15.5 13.5V18.5M13 16H18" stroke-width="1.5"/>'),
    'page_setup': ('dc-artboard-options.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M6 4H14L18 8V20H6Z M14 4V8H18" stroke-width="1.25"/>'),
    'new': ('file-plus.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/><path d="M9 15h6"/><path d="M12 18v-6"/>'),
    'open': ('folder-open.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>'),
    'lock_ratio': ('link.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'),
    'visibility': ('eye.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>'),
    'visibility_off': ('eye-off.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/><path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/><path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/><path d="m2 2 20 20"/>'),
    'plus': ('plus.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M5 12h14"/><path d="M12 5v14"/>'),
    'rulers': ('ruler.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.41 2.41 0 0 1 0-3.4l2.6-2.6a2.41 2.41 0 0 1 3.4 0Z"/><path d="m14.5 12.5 2-2"/><path d="m11.5 9.5 2-2"/><path d="m8.5 6.5 2-2"/><path d="m17.5 15.5 2-2"/>'),
    'guides': ('dc-guide-horizontal.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect x="3" y="3" width="4" height="18"/><path d="M5 6.5h2M5 9.5h2M5 14.5h2M5 17.5h2"/><path d="M9.5 12H21"/>'),
    'mat': ('dc-rect-grid.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<rect x="4" y="4" width="16" height="16"/><path d="M4 9.3h16M4 14.6h16M9.3 4v16M14.6 4v16"/>'),
    'grid': ('grid-3x3.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<rect rx="2" x="3" y="3" width="18" height="18"/><path d="M3 9h18"/><path d="M3 15h18"/><path d="M9 3v18"/><path d="M15 3v18"/>'),
    'save': ('save.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7"/><path d="M7 3v4a1 1 0 0 0 1 1h7"/>'),
    'undo': ('undo-2.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11"/>'),
    'redo': ('redo-2.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5A5.5 5.5 0 0 0 4 14.5A5.5 5.5 0 0 0 9.5 20H13"/>'),
    'shape': ('shapes.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M8.3 10a.7.7 0 0 1-.626-1.079L11.4 3a.7.7 0 0 1 1.198-.043L16.3 8.9a.7.7 0 0 1-.572 1.1Z"/><rect rx="1" x="3" y="14" width="7" height="7"/><circle cx="17.5" cy="17.5" r="3.5"/>'),
    'text': ('type.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M12 4v16"/><path d="M4 7V5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v2"/><path d="M9 20h6"/>'),
    'image': ('image.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<rect rx="2" ry="2" x="3" y="3" width="18" height="18"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>'),
    'trace': ('wand-sparkles.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m21.64 3.64-1.28-1.28a1.21 1.21 0 0 0-1.72 0L2.36 18.64a1.21 1.21 0 0 0 0 1.72l1.28 1.28a1.2 1.2 0 0 0 1.72 0L21.64 5.36a1.2 1.2 0 0 0 0-1.72"/><path d="m14 7 3 3"/><path d="M5 6v4"/><path d="M19 14v4"/><path d="M10 2v2"/><path d="M7 8H3"/><path d="M21 16h-4"/><path d="M11 3H9"/>'),
    'fit': ('maximize-2.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M15 3h6v6"/><path d="m21 3-7 7"/><path d="m3 21 7-7"/><path d="M9 21H3v-6"/>'),
    'color': ('palette.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M12 22a1 1 0 0 1 0-20 10 9 0 0 1 10 9 5 5 0 0 1-5 5h-2.25a1.75 1.75 0 0 0-1.4 2.8l.3.4a1.75 1.75 0 0 1-1.4 2.8z"/><circle cx="13.5" cy="6.5" r=".5" fill="currentColor"/><circle cx="17.5" cy="10.5" r=".5" fill="currentColor"/><circle cx="6.5" cy="12.5" r=".5" fill="currentColor"/><circle cx="8.5" cy="7.5" r=".5" fill="currentColor"/>'),
    'duplicate': ('copy.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<rect rx="2" ry="2" x="8" y="8" width="14" height="14"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>'),
    'delete': ('trash-2.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M3 6h18"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>'),
    'more': ('ellipsis.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>'),
    'group': ('group.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M3 7V5c0-1.1.9-2 2-2h2"/><path d="M17 3h2c1.1 0 2 .9 2 2v2"/><path d="M21 17v2c0 1.1-.9 2-2 2h-2"/><path d="M7 21H5c-1.1 0-2-.9-2-2v-2"/><rect rx="1" x="7" y="7" width="7" height="5"/><rect rx="1" x="10" y="12" width="7" height="5"/>'),
    'ungroup': ('ungroup.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<rect rx="2" x="11" y="14" width="10" height="7"/><rect rx="2" x="3" y="3" width="10" height="7"/>'),
    'align': ('dc-align.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M4 3v18"/><rect x="7" y="6" width="12" height="4"/><rect x="7" y="14" width="7" height="4"/>'),
    'lock': ('lock.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<rect rx="2" ry="2" x="3" y="11" width="18" height="11"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>'),
    'unlock': ('lock-open.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<rect rx="2" ry="2" x="3" y="11" width="18" height="11"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>'),
    'path': ('spline.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><path d="M5 17A12 12 0 0 1 17 5"/>'),
    'turn_left': ('rotate-ccw.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>'),
    'turn_right': ('rotate-cw.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>'),
    'flip_horizontal': ('flip-horizontal-2.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M10 12H8"/><path d="M16 12h-2"/><path d="M22 12h-2"/><path d="M4 12H2"/><path d="M7.298 20.288A1 1 0 008 22h8a1 1 0 00.703-1.712l-3.991-3.99a1 1 0 00-1.424-.001z"/><path d="M7.298 3.712A1 1 0 018 2h8a1 1 0 01.703 1.712l-3.991 3.99a1 1 0 01-1.424.001z"/>'),
    'flip_vertical': ('flip-vertical-2.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M12 14v2"/><path d="M12 20v2"/><path d="M12 2v2"/><path d="M12 8v2"/><path d="M20.288 16.703A1 1 0 0022 16V8a1 1 0 00-1.712-.703l-3.99 3.991a1 1 0 00-.001 1.424z"/><path d="M3.712 16.703A1 1 0 012 16V8a1 1 0 011.712-.703l3.99 3.991a1 1 0 01.001 1.424z"/>'),
    'align_left': ('dc-al-left.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<path d="M4.75 3V21" stroke-width="1.5"/><rect x="7" y="6" width="12" height="4.5" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="7" y="13.5" width="7" height="4.5" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'align_hcenter': ('dc-al-hcenter.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<path d="M12 3V21" stroke-width="1.5"/><rect x="5" y="6" width="14" height="4.5" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="8" y="13.5" width="8" height="4.5" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'align_right': ('dc-al-right.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<path d="M19.25 3V21" stroke-width="1.5"/><rect x="5" y="6" width="12" height="4.5" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="10" y="13.5" width="7" height="4.5" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'space_horizontal': ('dc-dist-hspace.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<rect x="3" y="6" width="5" height="14" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="16" y="6" width="5" height="14" fill="currentColor" stroke="none" fill-opacity="1.0"/><path d="M9.5 3H14.5" stroke-width="1.25"/><path d="M9.5 2V4M14.5 2V4" stroke-width="1.25"/>'),
    'align_top': ('dc-al-top.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<path d="M3 4.75H21" stroke-width="1.5"/><rect x="6" y="7" width="4.5" height="12" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="13.5" y="7" width="4.5" height="7" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'align_vcenter': ('dc-al-vcenter.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<path d="M3 12H21" stroke-width="1.5"/><rect x="6" y="5" width="4.5" height="14" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="13.5" y="8" width="4.5" height="8" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'align_bottom': ('dc-al-bottom.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<path d="M3 19.25H21" stroke-width="1.5"/><rect x="6" y="5" width="4.5" height="12" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="13.5" y="10" width="4.5" height="7" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'space_vertical': ('dc-dist-vspace.svg', 1.5, '2 2 20 20', 'none|currentColor',
        '<rect x="6" y="3" width="14" height="5" fill="currentColor" stroke="none" fill-opacity="1.0"/><rect x="6" y="16" width="14" height="5" fill="currentColor" stroke="none" fill-opacity="1.0"/><path d="M3 9.5V14.5" stroke-width="1.25"/><path d="M2 9.5H4M2 14.5H4" stroke-width="1.25"/>'),
    'chevron_right': ('chevron-right.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m9 18 6-6-6-6"/>'),
    'chevron_down': ('chevron-down.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m6 9 6 6 6-6"/>'),
    'send': ('dc-arrow-right.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M5 12H19M13.5 6.5L19 12L13.5 17.5" stroke-width="1.6"/>'),
    'warning': ('dc-gamut.svg', 1.5, '0 0 24 24', 'none|currentColor',
        '<path d="M12 3.5L21 19.5H3Z" stroke-width="1.5"/><path d="M12 9V14" stroke-width="1.75"/><rect x="11.1" y="15.8" width="1.8" height="1.8" fill="currentColor" stroke="none" fill-opacity="1.0"/>'),
    'info': ('info.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>'),
    'settings': ('settings.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12" cy="12" r="3"/>'),
    'minus': ('minus.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M5 12h14"/>'),
    'search': ('search.svg', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>'),
    'snap': ('drawn for Cutline', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M5 4h4v8a3 3 0 0 0 6 0V4h4v8a7 7 0 0 1-14 0Z"/><path d="M5 8h4"/><path d="M15 8h4"/>'),
    'import': ('drawn for Cutline', 2.0, '0 0 24 24', 'none|currentColor',
        '<path d="M12 3v11"/><path d="M7.5 9.5 12 14l4.5-4.5"/><path d="M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>'),
    'check': ('drawn for Cutline', 2.0, '0 0 24 24', 'none|currentColor',
        '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 2.8 2.8L16.5 9"/>'),}


@dataclass(frozen=True)
class Icon:
    strokes: tuple   # polylines on the 24-unit grid, drawn with a round pen
    widths: tuple    # each polyline's pen width, in grid units
    fills: tuple     # (polygon, alpha) drawn solid


def _paint(value):
    return value is not None and value.strip().lower() not in ("none", "transparent", "")


def _load(width, viewbox, defaults, markup):
    vx, vy, vw, vh = (float(n) for n in viewbox.split())
    scale = 24 / max(vw, vh)
    fill_default, stroke_default = defaults.split("|")
    strokes, widths, fills = [], [], []
    for element in ET.fromstring(f"<g>{markup}</g>"):
        matrix = parse_transform(element.get("transform"))
        alpha = float(element.get("opacity", "1")) * float(element.get("fill-opacity", "1"))
        filled = _paint(element.get("fill", fill_default))
        stroked = _paint(element.get("stroke", stroke_default))
        pen = float(element.get("stroke-width", width)) * scale
        for points, closed in _shape_subpaths(element, TOLERANCE):
            grid = tuple((round((px - vx) * scale, 3), round((py - vy) * scale, 3))
                         for px, py in (apply(matrix, x, y) for x, y in points))
            if filled and len(grid) > 2:
                fills.append((grid, alpha))
            if stroked:
                strokes.append(grid + grid[:1] if closed else grid)
                widths.append(pen)
    return Icon(tuple(strokes), tuple(widths), tuple(fills))


ICONS = {key: _load(width, viewbox, defaults, markup)
         for key, (_source, width, viewbox, defaults, markup) in SOURCES.items()}
