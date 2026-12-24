//! DXF parsing for `cutline.importer.load_dxf`.
//!
//! Text rules follow Python, because the importer's results and messages are
//! defined by them: lines split as `str.splitlines`, whitespace is trimmed as
//! `str.strip`, and numbers are read as `float()` and `int()`. Floating-point
//! operations run in a fixed order so that results are reproducible.
//!
//! The file is scanned twice and no list of group pairs is kept, so memory is
//! bounded by the flattened points and the vertices of one polyline.

use crate::svgpath::{expand_bulges, ParseErr, ERR_TOO_MANY};
use std::collections::HashMap;
use std::f64::consts::PI;
use std::ptr;
use std::slice;

type Pt = (f64, f64);

pub const OK: i32 = 1;
/// An invalid argument, or a panic inside the library.
pub const ERR_INTERNAL: i32 = 0;
/// A group code passes `str.isdigit` but `int()` refuses it.
pub const ERR_GROUP_CODE: i32 = -1;
pub const ERR_NO_ENTITIES: i32 = -2;
pub const ERR_NOT_A_NUMBER: i32 = -3;
pub const ERR_NOT_FINITE: i32 = -4;
pub const ERR_ENTITY_COUNT: i32 = -5;
pub const ERR_POINT_COUNT: i32 = -6;
pub const ERR_NO_PATHS: i32 = -7;
pub const ERR_COORDINATES: i32 = -8;
/// An arc angle overflowed to infinity; `error_group` is its sign.
pub const ERR_ANGLE: i32 = -9;
pub const ERR_BULGE: i32 = -10;
/// The chord count of an arc overflowed to negative infinity.
pub const ERR_ARC_STEPS: i32 = -11;

/// Python's default limit on the digits `int()` converts.
const MAX_INT_DIGITS: usize = 4300;

/// Values of `Path::color` other than an RGB value: `-n` is AutoCAD color
/// index n (1 to 255).
const NO_COLOR: i64 = -256;

/// Entity types that are reported and not imported, in sorted order. Bit n
/// of `DxfResult::ignored` stands for entry n.
const IGNORED: [&str; 5] = ["ELLIPSE", "INSERT", "MTEXT", "SPLINE", "TEXT"];

#[derive(Debug, PartialEq)]
struct Error<'a> {
    status: i32,
    group: i32,
    text: &'a str,
}

fn error(status: i32) -> Error<'static> {
    Error { status, group: 0, text: "" }
}

/// Non-ASCII characters in the text for which `str.isdigit` is true, as
/// (code point, value) pairs sorted by code point. The value is above 9 for
/// digits that `int()` and `float()` refuse, such as superscripts.
struct Digits<'a>(&'a [u32]);

impl Digits<'_> {
    fn get(&self, c: char) -> Option<u32> {
        if self.0.is_empty() {
            return None;
        }
        let (mut low, mut high) = (0, self.0.len() / 2);
        while low < high {
            let mid = (low + high) / 2;
            match self.0[2 * mid].cmp(&(c as u32)) {
                std::cmp::Ordering::Equal => return Some(self.0[2 * mid + 1]),
                std::cmp::Ordering::Less => low = mid + 1,
                std::cmp::Ordering::Greater => high = mid,
            }
        }
        None
    }

    /// The text with decimal digits as ASCII and other non-ASCII characters
    /// as '?', which no number contains.
    fn to_ascii(&self, text: &str) -> String {
        text.chars()
            .map(|c| match self.get(c) {
                _ if c.is_ascii() => c,
                Some(v) if v <= 9 => (b'0' + v as u8) as char,
                _ => '?',
            })
            .collect()
    }
}

/// Removes underscores as Python number parsing does: each one must stand
/// between two digits.
fn without_underscores(text: &str) -> Option<String> {
    let mut out = String::with_capacity(text.len());
    let mut prev = '\0';
    for c in text.chars() {
        if c == '_' {
            if !prev.is_ascii_digit() {
                return None;
            }
        } else {
            if prev == '_' && !c.is_ascii_digit() {
                return None;
            }
            out.push(c);
        }
        prev = c;
    }
    (prev != '_').then_some(out)
}

/// Python `float(text)` for stripped text; `None` where it raises.
fn py_float(text: &str, digits: &Digits) -> Option<f64> {
    if text.bytes().all(|b| b < 0x80 && b != b'_') {
        return text.parse().ok();
    }
    without_underscores(&digits.to_ascii(text))?.parse().ok()
}

/// Python `int(text)` for stripped text, saturated to `i64`; `None` where it
/// raises.
fn py_int(text: &str, digits: &Digits) -> Option<i64> {
    let plain;
    let mut body = text;
    if text.bytes().any(|b| b >= 0x80 || b == b'_') {
        plain = without_underscores(&digits.to_ascii(text))?;
        body = &plain;
    }
    let negative = body.starts_with('-');
    if negative || body.starts_with('+') {
        body = &body[1..];
    }
    if body.is_empty() || body.len() > MAX_INT_DIGITS || !body.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let value = body.bytes().fold(0_i64, |n, b| n.saturating_mul(10).saturating_add((b - b'0') as i64));
    Some(if negative { -value } else { value })
}

/// Python `str.strip()`.
fn strip(text: &str) -> &str {
    if let [first, .., last] = text.as_bytes() {
        if (0x21..0x80).contains(first) && (0x21..0x80).contains(last) {
            return text;
        }
    }
    text.trim_matches(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c))
}

/// The (group code, value) pairs from a byte offset on. Pairs whose code is
/// not a number are skipped.
struct Pairs<'a> {
    text: &'a str,
    pos: usize,
    digits: &'a Digits<'a>,
}

impl<'a> Pairs<'a> {
    /// The next line, split as `str.splitlines`.
    fn line(&mut self) -> Option<&'a str> {
        let bytes = self.text.as_bytes();
        let start = self.pos;
        if start >= bytes.len() {
            return None;
        }
        let mut i = start;
        while i < bytes.len() {
            let width = match bytes[i] {
                b'\r' if bytes.get(i + 1) == Some(&b'\n') => 2,
                0x0a..=0x0d | 0x1c..=0x1e => 1,
                0xc2 if bytes.get(i + 1) == Some(&0x85) => 2,
                0xe2 if matches!(bytes.get(i + 1..i + 3), Some([0x80, 0xa8 | 0xa9])) => 3,
                _ => {
                    i += 1;
                    continue;
                }
            };
            self.pos = i + width;
            return Some(&self.text[start..i]);
        }
        self.pos = bytes.len();
        Some(&self.text[start..])
    }

    fn next(&mut self) -> Result<Option<(i64, &'a str)>, Error<'a>> {
        loop {
            let (Some(code), Some(value)) = (self.line(), self.line()) else {
                return Ok(None);
            };
            let code = strip(code);
            let body = code.trim_start_matches('-');
            if body.is_empty() || !body.chars().all(|c| c.is_ascii_digit() || self.digits.get(c).is_some()) {
                continue;
            }
            return match py_int(code, self.digits) {
                Some(number) => Ok(Some((number, strip(value)))),
                None => Err(Error { status: ERR_GROUP_CODE, group: 0, text: code }),
            };
        }
    }
}

/// What the first scan finds.
struct Header<'a> {
    /// Offset of the pair after the ENTITIES section name.
    entities: Option<usize>,
    units: Option<&'a str>,
    has_extent: bool,
    /// The $EXTMAX y value, or NaN when it is missing or unreadable.
    top: f64,
}

fn read_header<'a>(text: &'a str, digits: &'a Digits<'a>) -> Result<Header<'a>, Error<'a>> {
    let mut pairs = Pairs { text, pos: 0, digits };
    let mut header = Header { entities: None, units: None, has_extent: false, top: f64::NAN };
    let mut units_seen = false;
    let mut units_next = false;
    let mut extent_pairs = 0;
    while let Some((code, value)) = pairs.next()? {
        if units_next {
            header.units = Some(value);
            units_next = false;
        }
        if extent_pairs > 0 {
            extent_pairs -= 1;
            if code == 20 {
                header.top = py_float(value, digits).unwrap_or(f64::NAN);
                extent_pairs = 0;
            }
        }
        if code == 2 && value == "ENTITIES" && header.entities.is_none() {
            header.entities = Some(pairs.pos);
        } else if code == 9 && value == "$INSUNITS" && !units_seen {
            units_seen = true;
            units_next = true;
        } else if code == 9 && value == "$EXTMAX" && !header.has_extent {
            header.has_extent = true;
            extent_pairs = 5;
        }
    }
    Ok(header)
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    /// No entity: its groups are skipped.
    None,
    Line,
    Circle,
    Arc,
    LwPolyline,
    Polyline,
    Other,
}

struct Path {
    kind: Kind,
    closed: bool,
    count: usize,
    color: i64,
    layer: usize,
}

struct Entity<'a> {
    kind: Kind,
    /// The first value of each group in `SLOTS`.
    first: [Option<&'a str>; SLOTS.len()],
    pts: Vec<Pt>,
    bulges: Vec<f64>,
    closed: bool,
}

const SLOTS: [i64; 11] = [8, 10, 20, 11, 21, 40, 50, 51, 62, 70, 420];

fn slot(code: i64) -> Option<usize> {
    SLOTS.iter().position(|&c| c == code)
}

struct Walker<'a> {
    digits: &'a Digits<'a>,
    tolerance: f64,
    max_points: usize,
    entity: Entity<'a>,
    points: Vec<Pt>,
    paths: Vec<Path>,
    layers: Vec<&'a str>,
    layer_index: HashMap<&'a str, usize>,
    ignored: u32,
}

/// Python `int(value) & 1` for a finite value.
fn is_odd(value: f64) -> bool {
    (value.trunc() % 2.0).abs() == 1.0
}

/// Chord count for an arc: within the chord tolerance, from `least` to 400.
/// `None` when the count of a negative sweep overflows.
fn arc_steps(sweep: f64, radius: f64, tolerance: f64, least: f64) -> Option<usize> {
    let ratio = 1.0 - tolerance / radius;
    let ratio = if ratio < 1.0 { ratio } else { 1.0 };
    let half = (if ratio > -1.0 { ratio } else { -1.0 }).acos();
    if half <= 0.0 {
        return Some(400); // a radius so large that no chord count meets the tolerance
    }
    let steps = sweep / (2.0 * half);
    if steps == f64::NEG_INFINITY {
        return None;
    }
    let steps = if steps > 400.0 { 400.0 } else { steps.ceil() };
    Some((if steps > least { steps } else { least }) as usize)
}

impl<'a> Walker<'a> {
    fn number(&self, group: i64, text: &'a str) -> Result<f64, Error<'a>> {
        let status = match py_float(text, self.digits) {
            Some(value) if value.is_finite() => return Ok(value),
            Some(_) => ERR_NOT_FINITE,
            None => ERR_NOT_A_NUMBER,
        };
        Err(Error { status, group: group as i32, text })
    }

    /// The first value of a group, or 0 when the entity does not have it.
    fn first(&self, group: i64) -> Result<f64, Error<'a>> {
        match slot(group).and_then(|i| self.entity.first[i]) {
            Some(text) => self.number(group, text),
            None => Ok(0.0),
        }
    }

    fn begin(&mut self, value: &str) {
        self.entity.kind = match value {
            "LINE" => Kind::Line,
            "CIRCLE" => Kind::Circle,
            "ARC" => Kind::Arc,
            "LWPOLYLINE" => Kind::LwPolyline,
            "POLYLINE" => Kind::Polyline,
            _ => Kind::Other,
        };
        if let Some(bit) = IGNORED.iter().position(|&name| name == value) {
            self.ignored |= 1 << bit;
        }
    }

    fn group(&mut self, code: i64, value: &'a str) -> Result<(), Error<'a>> {
        if let Some(i) = slot(code) {
            self.entity.first[i].get_or_insert(value);
        }
        match (self.entity.kind, code) {
            (Kind::Polyline, 70) => {
                if let Some(flags) = py_float(value, self.digits).filter(|v| v.is_finite()) {
                    self.entity.closed = is_odd(flags);
                }
            }
            (Kind::LwPolyline, 10) => {
                let x = self.number(code, value)?;
                self.entity.pts.push((x, 0.0));
                self.entity.bulges.push(0.0);
            }
            (Kind::LwPolyline, 20) if !self.entity.pts.is_empty() => {
                let y = self.number(code, value)?;
                self.entity.pts.last_mut().unwrap().1 = y;
            }
            // Group 42 follows only the vertices that have a bulge, so each
            // one belongs to the vertex before it.
            (Kind::LwPolyline, 42) if !self.entity.pts.is_empty() => {
                let bulge = self.number(code, value)?;
                *self.entity.bulges.last_mut().unwrap() = bulge;
            }
            _ => {}
        }
        Ok(())
    }

    fn arc(&mut self, whole: bool) -> Result<bool, Error<'a>> {
        let (cx, cy, r) = (self.first(10)?, self.first(20)?, self.first(40)?);
        let (mut a0, mut sweep) = (0.0, 2.0 * PI);
        if !whole {
            a0 = self.first(50)? * (PI / 180.0);
            let mut a1 = self.first(51)? * (PI / 180.0);
            if a1 <= a0 {
                a1 += 2.0 * PI;
            }
            sweep = a1 - a0;
        }
        if r <= 0.0 {
            return Ok(false);
        }
        let n = arc_steps(sweep, r, self.tolerance, if whole { 8.0 } else { 2.0 })
            .ok_or(error(ERR_ARC_STEPS))?;
        for i in 0..if whole { n } else { n + 1 } {
            let a = a0 + sweep * i as f64 / n as f64;
            if a.is_infinite() {
                return Err(Error { status: ERR_ANGLE, group: a.signum() as i32, text: "" });
            }
            self.points.push((cx + r * a.cos(), cy + r * a.sin()));
        }
        Ok(true)
    }

    fn polyline(&mut self) -> Result<bool, Error<'a>> {
        let entity = &self.entity;
        if entity.pts.len() < 2 {
            return Ok(false);
        }
        match expand_bulges(&entity.pts, &entity.bulges, entity.closed, self.tolerance) {
            Ok(pts) => self.points.extend(pts),
            Err(ParseErr::Syntax(ERR_TOO_MANY, _)) => return Err(error(ERR_POINT_COUNT)),
            Err(_) => return Err(error(ERR_BULGE)),
        }
        Ok(true)
    }

    fn color(&self) -> i64 {
        let read = |group, default| {
            slot(group)
                .and_then(|i| self.entity.first[i])
                .and_then(|text| py_float(text, self.digits))
                .filter(|v| v.is_finite())
                .unwrap_or(default)
        };
        let rgb: f64 = read(420, -1.0);
        if (0.0..=16_777_215.0).contains(&rgb) {
            return rgb as i64;
        }
        match read(62, 256.0) as i64 {
            index @ 1..=255 => -index,
            _ => NO_COLOR,
        }
    }

    /// Adds the path of the current entity, if it has one, and clears it.
    fn finish(&mut self) -> Result<(), Error<'a>> {
        let start = self.points.len();
        let kind = self.entity.kind;
        let added = match kind {
            Kind::Line => {
                let from = (self.first(10)?, self.first(20)?);
                let to = (self.first(11)?, self.first(21)?);
                self.points.extend([from, to]);
                true
            }
            Kind::Circle => {
                self.entity.closed = true;
                self.arc(true)?
            }
            Kind::Arc => self.arc(false)?,
            Kind::LwPolyline => {
                self.entity.closed = is_odd(self.first(70)?);
                self.polyline()?
            }
            Kind::Polyline => self.polyline()?,
            Kind::Other | Kind::None => false,
        };
        if added {
            if self.points.len() > self.max_points {
                return Err(error(ERR_POINT_COUNT));
            }
            // Layer 0 of the result is the default for entities without one.
            let layer = match slot(8).and_then(|i| self.entity.first[i]) {
                None => 0,
                Some(name) => *self.layer_index.entry(name).or_insert_with(|| {
                    self.layers.push(name);
                    self.layers.len()
                }),
            };
            self.paths.push(Path {
                kind,
                closed: self.entity.closed,
                count: self.points.len() - start,
                color: self.color(),
                layer,
            });
        }
        self.entity.kind = Kind::None;
        self.entity.first = [None; SLOTS.len()];
        self.entity.pts.clear();
        self.entity.bulges.clear();
        self.entity.closed = false;
        Ok(())
    }

    /// Reads the groups of one VERTEX and returns the pair that ends it.
    fn vertex(&mut self, pairs: &mut Pairs<'a>) -> Result<Option<(i64, &'a str)>, Error<'a>> {
        let (mut x, mut y, mut bulge) = (0.0, 0.0, 0.0);
        let end = loop {
            match pairs.next()? {
                Some((10, v)) => x = self.number(10, v)?,
                Some((20, v)) => y = self.number(20, v)?,
                Some((42, v)) => bulge = self.number(42, v)?,
                Some((code, _)) if code != 0 => {}
                end => break end,
            }
        };
        self.entity.pts.push((x, y));
        self.entity.bulges.push(bulge);
        Ok(end)
    }

    fn walk(&mut self, pairs: &mut Pairs<'a>, max_entities: usize) -> Result<(), Error<'a>> {
        let mut entities = 0;
        let mut next = pairs.next()?;
        while let Some((code, value)) = next {
            if code != 0 {
                if self.entity.kind != Kind::None {
                    self.group(code, value)?;
                }
            } else if value == "VERTEX" && self.entity.kind == Kind::Polyline {
                next = self.vertex(pairs)?;
                continue;
            } else {
                self.finish()?;
                if value == "ENDSEC" {
                    break;
                }
                if value != "SEQEND" {
                    entities += 1;
                    if entities > max_entities {
                        return Err(error(ERR_ENTITY_COUNT));
                    }
                    self.begin(value);
                }
            }
            next = pairs.next()?;
        }
        self.finish()
    }
}

struct Drawing<'a> {
    header: Header<'a>,
    points: Vec<Pt>,
    paths: Vec<Path>,
    layers: Vec<&'a str>,
    ignored: u32,
    width: f64,
    height: f64,
}

struct Options<'a> {
    tolerance: f64,
    max_entities: usize,
    max_points: usize,
    /// ($INSUNITS code, millimeters per unit); 1 for any other code.
    units: &'a [f64],
}

/// `max(values) - min(values)` with Python's choice between equal values.
fn extent(values: impl Iterator<Item = f64> + Clone) -> f64 {
    let max = values.clone().reduce(|m, v| if v > m { v } else { m });
    let min = values.reduce(|m, v| if v < m { v } else { m });
    max.unwrap_or(0.0) - min.unwrap_or(0.0)
}

fn load<'a>(text: &'a str, digits: &'a Digits<'a>, options: &Options) -> Result<Drawing<'a>, Error<'a>> {
    let header = read_header(text, digits)?;
    let pos = header.entities.ok_or(error(ERR_NO_ENTITIES))?;
    let mut walker = Walker {
        digits,
        tolerance: options.tolerance,
        max_points: options.max_points,
        entity: Entity {
            kind: Kind::None,
            first: [None; SLOTS.len()],
            pts: Vec::new(),
            bulges: Vec::new(),
            closed: false,
        },
        points: Vec::new(),
        paths: Vec::new(),
        layers: Vec::new(),
        layer_index: HashMap::new(),
        ignored: 0,
    };
    walker.walk(&mut Pairs { text, pos, digits }, options.max_entities)?;
    let Walker { mut points, paths, layers, ignored, .. } = walker;
    if paths.is_empty() {
        return Err(error(ERR_NO_PATHS));
    }

    // DXF counts y upward; the importer counts downward from the page top,
    // which is $EXTMAX when it is above the drawing.
    let mut top = points[0].1;
    for p in &points {
        if p.1 > top {
            top = p.1;
        }
    }
    if header.top.is_finite() && header.top > top {
        top = header.top;
    }
    let scale = header
        .units
        .and_then(|text| py_int(text, digits))
        .and_then(|code| options.units.chunks_exact(2).find(|u| u[0] == code as f64))
        .map_or(1.0, |u| u[1]);
    for p in &mut points {
        *p = (p.0 * scale, (top - p.1) * scale);
    }
    if !points.iter().all(|p| p.0.is_finite() && p.1.is_finite()) {
        return Err(error(ERR_COORDINATES));
    }
    let width = extent(points.iter().map(|p| p.0));
    let height = extent(points.iter().map(|p| p.1));
    Ok(Drawing { header, points, paths, layers, ignored, width, height })
}

// ---------------------------------------------------------------------------
// C ABI
// ---------------------------------------------------------------------------

/// The result of `cutline_dxf_parse`. Text is given as byte offsets and
/// lengths into the input.
#[repr(C)]
pub struct DxfResult {
    /// `2 * n_points` coordinates in millimeters, all paths in order.
    points: *mut f64,
    n_points: usize,
    /// Five values per path: entity type (0 LINE, 1 CIRCLE, 2 ARC,
    /// 3 LWPOLYLINE, 4 POLYLINE), closed, point count, color (an RGB value,
    /// `-n` for color index n, or -256 for none) and layer (0 for the
    /// default, n for entry n - 1 of `layers`).
    paths: *mut i64,
    n_paths: usize,
    /// Offset and length of each layer name.
    layers: *mut usize,
    n_layers: usize,
    width: f64,
    height: f64,
    /// The $INSUNITS value; `has_units` is 0 when the file has none.
    units_offset: usize,
    units_len: usize,
    has_units: i32,
    has_extent: i32,
    /// Bit n is set when entity type n of ELLIPSE, INSERT, MTEXT, SPLINE and
    /// TEXT was skipped.
    ignored: u32,
    /// The group code and text of the value an error refers to.
    error_group: i32,
    error_offset: usize,
    error_len: usize,
}

impl DxfResult {
    const EMPTY: DxfResult = DxfResult {
        points: ptr::null_mut(),
        n_points: 0,
        paths: ptr::null_mut(),
        n_paths: 0,
        layers: ptr::null_mut(),
        n_layers: 0,
        width: 0.0,
        height: 0.0,
        units_offset: 0,
        units_len: 0,
        has_units: 0,
        has_extent: 0,
        ignored: 0,
        error_group: 0,
        error_offset: 0,
        error_len: 0,
    };
}

fn into_raw<T>(values: Vec<T>) -> *mut T {
    Box::into_raw(values.into_boxed_slice()) as *mut T
}

/// # Safety
///
/// `ptr` must be null or come from `into_raw` with `len` values.
unsafe fn free_raw<T>(ptr: *mut T, len: usize) {
    if !ptr.is_null() {
        drop(unsafe { Box::from_raw(ptr::slice_from_raw_parts_mut(ptr, len)) });
    }
}

/// # Safety
///
/// `ptr` must point to `len` readable values, or be null with length 0.
unsafe fn input<'a, T>(ptr: *const T, len: usize) -> Option<&'a [T]> {
    if len == 0 {
        Some(&[])
    } else if ptr.is_null() || len > isize::MAX as usize / std::mem::size_of::<T>() {
        None
    } else {
        Some(unsafe { slice::from_raw_parts(ptr, len) })
    }
}

/// Reads the paths of a DXF. Returns 1 and fills `*out` on success; release
/// it with `cutline_dxf_free`. Otherwise returns `ERR_INTERNAL` or a negative
/// `ERR_*` code, and `*out` holds only the `error_*` fields.
///
/// # Safety
///
/// `text` must point to `text_len` bytes of UTF-8, `digits` to `2 * n_digits`
/// values as described at `Digits`, and `units` to `2 * n_units` doubles
/// (unit code, millimeters per unit). Each may be null with length 0. `out`
/// must be valid for writes and must not hold an unreleased result.
#[no_mangle]
pub unsafe extern "C" fn cutline_dxf_parse(
    text: *const u8,
    text_len: usize,
    digits: *const u32,
    n_digits: usize,
    units: *const f64,
    n_units: usize,
    tolerance: f64,
    max_entities: usize,
    max_points: usize,
    out: *mut DxfResult,
) -> i32 {
    crate::ffi_guard(ERR_INTERNAL, || {
        if out.is_null() {
            return ERR_INTERNAL;
        }
        unsafe { ptr::write(out, DxfResult::EMPTY) };
        let (Some(digits_len), Some(units_len)) = (n_digits.checked_mul(2), n_units.checked_mul(2)) else {
            return ERR_INTERNAL;
        };
        let (Some(text), Some(digits), Some(units)) =
            (unsafe { (input(text, text_len), input(digits, digits_len), input(units, units_len)) })
        else {
            return ERR_INTERNAL;
        };
        let Ok(text) = std::str::from_utf8(text) else {
            return ERR_INTERNAL;
        };
        let offset = |part: &str| (part.as_ptr() as usize).saturating_sub(text.as_ptr() as usize);
        let digits = Digits(digits);
        let options = Options { tolerance, max_entities, max_points, units };
        let drawing = match load(text, &digits, &options) {
            Ok(drawing) => drawing,
            Err(e) => {
                if !e.text.is_empty() {
                    unsafe {
                        (*out).error_offset = offset(e.text);
                        (*out).error_len = e.text.len();
                    }
                }
                unsafe { (*out).error_group = e.group };
                return e.status;
            }
        };
        let points: Vec<f64> = drawing.points.iter().flat_map(|p| [p.0, p.1]).collect();
        let paths: Vec<i64> = drawing
            .paths
            .iter()
            .flat_map(|p| {
                [p.kind as i64 - Kind::Line as i64, p.closed as i64, p.count as i64, p.color, p.layer as i64]
            })
            .collect();
        let layers: Vec<usize> = drawing.layers.iter().flat_map(|name| [offset(name), name.len()]).collect();
        let units = drawing.header.units;
        let result = DxfResult {
            n_points: drawing.points.len(),
            n_paths: drawing.paths.len(),
            n_layers: drawing.layers.len(),
            points: into_raw(points),
            paths: into_raw(paths),
            layers: into_raw(layers),
            width: drawing.width,
            height: drawing.height,
            units_offset: units.map_or(0, offset),
            units_len: units.map_or(0, str::len),
            has_units: units.is_some() as i32,
            has_extent: drawing.header.has_extent as i32,
            ignored: drawing.ignored,
            ..DxfResult::EMPTY
        };
        unsafe { ptr::write(out, result) };
        OK
    })
}

/// Releases the buffers of a result and clears it.
///
/// # Safety
///
/// `result` must be null or point to a `DxfResult` written by
/// `cutline_dxf_parse`.
#[no_mangle]
pub unsafe extern "C" fn cutline_dxf_free(result: *mut DxfResult) {
    crate::ffi_guard((), || {
        if result.is_null() {
            return;
        }
        unsafe {
            let r = ptr::replace(result, DxfResult::EMPTY);
            free_raw(r.points, 2 * r.n_points);
            free_raw(r.paths, 5 * r.n_paths);
            free_raw(r.layers, 2 * r.n_layers);
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const ARABIC: Digits = Digits(&[0xb2, 255, 0x661, 1, 0x662, 2]);

    fn parse(text: &[u8], units: *const f64, n_units: usize, out: *mut DxfResult) -> i32 {
        unsafe {
            cutline_dxf_parse(text.as_ptr(), text.len(), ptr::null(), 0, units, n_units, 0.025, 10, 1000, out)
        }
    }

    #[test]
    fn numbers_follow_python() {
        for (text, want) in [
            ("1_0.5", Some(10.5)),
            ("1__0", None),
            ("1_.5", None),
            ("_1", None),
            ("1_", None),
            (".5", Some(0.5)),
            ("5.", Some(5.0)),
            (".", None),
            ("0x10", None),
            ("1 2", None),
            ("\u{661}\u{662}", Some(12.0)),
            ("\u{b2}", None),
            ("1e999", Some(f64::INFINITY)),
        ] {
            assert_eq!(py_float(text, &ARABIC), want, "{text}");
        }
        assert_eq!(py_int("+1_\u{662}", &ARABIC), Some(12));
        assert_eq!(py_int("--1", &ARABIC), None);
        assert_eq!(py_int(&"9".repeat(4300), &ARABIC), Some(i64::MAX));
        assert_eq!(py_int(&"9".repeat(4301), &ARABIC), None);
    }

    #[test]
    fn lines_split_as_python_splitlines() {
        let digits = Digits(&[]);
        let mut pairs = Pairs { text: "a\r\nb\rc\u{85}d\u{2028}e\x1cf\x1fg\n\nh\n", pos: 0, digits: &digits };
        let lines: Vec<&str> = std::iter::from_fn(|| pairs.line()).collect();
        assert_eq!(lines, ["a", "b", "c", "d", "e", "f\x1fg", "", "h"]);
    }

    #[test]
    fn invalid_arguments_and_errors_leave_an_empty_result() {
        let mut out = DxfResult::EMPTY;
        let line = b"2\nENTITIES\n0\nLINE\n11\n5\n";
        assert_eq!(parse(line, ptr::null(), 0, ptr::null_mut()), ERR_INTERNAL);
        assert_eq!(parse(line, ptr::null(), 1, &mut out), ERR_INTERNAL);
        assert_eq!(parse(line, ptr::null(), usize::MAX, &mut out), ERR_INTERNAL);
        assert_eq!(parse(b"0\n\xff\n", ptr::null(), 0, &mut out), ERR_INTERNAL);
        assert_eq!(parse(b"", ptr::null(), 0, &mut out), ERR_NO_ENTITIES);
        assert_eq!(parse(b"2\nENTITIES\n0\nLINE\n10\n x \n", ptr::null(), 0, &mut out), ERR_NOT_A_NUMBER);
        assert_eq!((out.error_group, out.error_offset, out.error_len), (10, 20, 1));
        assert!(out.points.is_null());
        assert_eq!(parse(line, ptr::null(), 0, &mut out), OK);
        assert_eq!((out.n_points, out.n_paths, out.width), (2, 1, 5.0));
        unsafe {
            cutline_dxf_free(&mut out);
            cutline_dxf_free(&mut out);
            cutline_dxf_free(ptr::null_mut());
        }
        assert!(out.points.is_null());
    }
}
