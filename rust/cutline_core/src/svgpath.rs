//! SVG path-data parsing and curve flattening, and DXF bulge-arc flattening.
//!
//! Backs `cutline.importer.parse_path_d` and `_expand_bulges`. Floating-point
//! operations run in the same order as the Python code so the output is
//! bit-identical where the platform libm matches. Any input the Python code
//! would reject, or that would make it raise (division by zero, a non-finite
//! value reaching ceil, sin or cos), returns an error status. Syntax errors in
//! path data report their kind and character offset so the caller can raise
//! the matching message.

use std::f64::consts::PI;
use std::slice;

type Pt = (f64, f64);

/// Marker for "the Python code would raise here".
#[derive(Debug)]
pub struct Fail;

type Res<T> = Result<T, Fail>;

/// Syntax error kinds of the path-data parser, as returned by the C ABI.
pub const ERR_MALFORMED: i32 = -1;
pub const ERR_FLAG: i32 = -2;
pub const ERR_NO_COMMAND: i32 = -3;
/// The result would exceed `MAX_PATH_POINTS`; not a syntax error.
pub const ERR_TOO_MANY: i32 = -4;

/// Most points one call may return. The Python importer caps a whole import
/// at the same count, so a larger result could only be refused there.
pub const MAX_PATH_POINTS: usize = 1_000_000;

/// Why `parse_path_d` failed.
#[derive(Debug)]
pub enum ParseErr {
    /// A syntax error: one of the `ERR_*` codes and the character offset.
    Syntax(i32, usize),
    /// A value that cannot be flattened (zero divisor, non-finite value).
    Arith,
}

impl From<Fail> for ParseErr {
    fn from(_: Fail) -> Self {
        ParseErr::Arith
    }
}

/// Python `min(a, b)`: returns `b` only when `b < a`.
fn pymin(a: f64, b: f64) -> f64 {
    if b < a {
        b
    } else {
        a
    }
}

/// Python `max(a, b)`: returns `b` only when `b > a`.
fn pymax(a: f64, b: f64) -> f64 {
    if b > a {
        b
    } else {
        a
    }
}

/// Python float division: zero divisor raises.
fn div(a: f64, b: f64) -> Res<f64> {
    if b == 0.0 {
        Err(Fail)
    } else {
        Ok(a / b)
    }
}

/// Python `math.sin`/`math.cos` raise on infinite input.
fn sin(x: f64) -> Res<f64> {
    if x.is_infinite() {
        Err(Fail)
    } else {
        Ok(x.sin())
    }
}

fn cos(x: f64) -> Res<f64> {
    if x.is_infinite() {
        Err(Fail)
    } else {
        Ok(x.cos())
    }
}

/// Exact product as (high, low) parts, as CPython's `dl_mul`.
fn dl_mul(x: f64, y: f64) -> (f64, f64) {
    let z = x * y;
    (z, x.mul_add(y, -z))
}

/// Exact sum of two values with `|a| >= |b|`, as CPython's `dl_fast_sum`.
fn dl_fast_sum(a: f64, b: f64) -> (f64, f64) {
    let hi = a + b;
    (hi, (a - hi) + b)
}

/// CPython's `vector_norm` (Python 3.12+) for the values in `vec`.
fn vector_norm(vec: &mut [f64], max: f64, found_nan: bool) -> f64 {
    if max.is_infinite() {
        return max;
    }
    if found_nan {
        return f64::NAN;
    }
    if max == 0.0 || vec.len() <= 1 {
        return max;
    }
    // frexp exponent of max: max = m * 2^e with 0.5 <= m < 1.
    let bits = max.to_bits();
    let raw_exp = ((bits >> 52) & 0x7ff) as i32;
    let max_e = if raw_exp == 0 {
        // Subnormal: handled by rescaling below.
        -1074
    } else {
        raw_exp - 1022
    };
    if max_e < -1023 {
        for v in vec.iter_mut() {
            *v /= f64::MIN_POSITIVE;
        }
        return f64::MIN_POSITIVE * vector_norm(vec, max / f64::MIN_POSITIVE, found_nan);
    }
    if max_e >= 1023 {
        for v in vec.iter_mut() {
            *v *= 0.25;
        }
        return 4.0 * vector_norm(vec, max * 0.25, found_nan);
    }
    // 2^-max_e is exact: -max_e is in -1023..=1023.
    let scale = f64::from_bits(((1023 - max_e) as u64) << 52);
    let mut csum = 1.0_f64;
    let mut frac1 = 0.0_f64;
    let mut frac2 = 0.0_f64;
    for &v in vec.iter() {
        let x = v * scale;
        let pr = dl_mul(x, x);
        let sm = dl_fast_sum(csum, pr.0);
        csum = sm.0;
        frac1 += pr.1;
        frac2 += sm.1;
    }
    let mut h = (csum - 1.0 + (frac1 + frac2)).sqrt();
    let pr = dl_mul(-h, h);
    let sm = dl_fast_sum(csum, pr.0);
    csum = sm.0;
    frac1 += pr.1;
    frac2 += sm.1;
    let x = csum - 1.0 + (frac1 + frac2);
    h += x / (2.0 * h);
    h / scale
}

/// Python `math.dist` for two 2D points.
fn dist(a: Pt, b: Pt) -> f64 {
    let mut v = [(a.0 - b.0).abs(), (a.1 - b.1).abs()];
    let mut max = 0.0_f64;
    let mut found_nan = false;
    for &x in &v {
        if x.is_nan() {
            found_nan = true;
        } else if x > max {
            max = x;
        }
    }
    vector_norm(&mut v, max, found_nan)
}

/// `int(math.ceil(x))` raises on NaN and infinity.
fn ceil_int(x: f64) -> Res<f64> {
    if x.is_finite() {
        Ok(x.ceil())
    } else {
        Err(Fail)
    }
}

fn clamp_unit(v: f64) -> f64 {
    pymax(-1.0, pymin(1.0, v))
}

fn finite(pts: &[Pt]) -> Res<()> {
    if pts.iter().all(|p| p.0.is_finite() && p.1.is_finite()) {
        Ok(())
    } else {
        Err(Fail)
    }
}

/// Python 3.12+ `sum()` of floats: Neumaier compensated summation, starting
/// from the first item (the int 0 start adds exactly).
fn py_sum(values: &[f64]) -> f64 {
    let mut total = 0.0_f64;
    let mut c = 0.0_f64;
    let mut first = true;
    for &x in values {
        if first {
            total = 0.0 + x;
            first = false;
            continue;
        }
        let t = total + x;
        if total.abs() >= x.abs() {
            c += (total - t) + x;
        } else {
            c += (x - t) + total;
        }
        total = t;
    }
    if c != 0.0 && c.is_finite() {
        total += c;
    }
    total
}

fn steps_for(points: &[Pt], tolerance: f64) -> Res<usize> {
    let dists: Vec<f64> = points.windows(2).map(|w| dist(w[0], w[1])).collect();
    let span = py_sum(&dists);
    if span <= 0.0 {
        return Ok(1);
    }
    let q = div(span, pymax(tolerance * 8.0, 1e-6))?;
    let n = ceil_int(q)?;
    Ok(pymax(2.0, pymin(200.0, n)) as usize)
}

fn cubic(p0: Pt, p1: Pt, p2: Pt, p3: Pt, tolerance: f64, out: &mut Vec<Pt>) -> Res<()> {
    finite(&[p0, p1, p2, p3])?;
    let n = steps_for(&[p0, p1, p2, p3], tolerance)?;
    let nf = n as f64;
    for i in 1..=n {
        let t = i as f64 / nf;
        let u = 1.0 - t;
        let a = u * u * u;
        let b = 3.0 * u * u * t;
        let c = 3.0 * u * t * t;
        let d = t * t * t;
        out.push((
            a * p0.0 + b * p1.0 + c * p2.0 + d * p3.0,
            a * p0.1 + b * p1.1 + c * p2.1 + d * p3.1,
        ));
    }
    Ok(())
}

fn quadratic(p0: Pt, p1: Pt, p2: Pt, tolerance: f64, out: &mut Vec<Pt>) -> Res<()> {
    finite(&[p0, p1, p2])?;
    let n = steps_for(&[p0, p1, p2], tolerance)?;
    let nf = n as f64;
    for i in 1..=n {
        let t = i as f64 / nf;
        let u = 1.0 - t;
        out.push((
            u * u * p0.0 + 2.0 * u * t * p1.0 + t * t * p2.0,
            u * u * p0.1 + 2.0 * u * t * p1.1 + t * t * p2.1,
        ));
    }
    Ok(())
}

fn angle(ux: f64, uy: f64, vx: f64, vy: f64) -> f64 {
    let dot = ux * vx + uy * vy;
    let det = ux * vy - uy * vx;
    det.atan2(dot)
}

#[allow(clippy::too_many_arguments)]
fn arc(
    p0: Pt,
    rx: f64,
    ry: f64,
    rotation: f64,
    large: bool,
    sweep: bool,
    p1: Pt,
    tolerance: f64,
    out: &mut Vec<Pt>,
) -> Res<()> {
    finite(&[p0, p1, (rx, ry), (rotation, tolerance)])?;
    if rx == 0.0 || ry == 0.0 || p0 == p1 {
        out.push(p1);
        return Ok(());
    }
    let (mut rx, mut ry) = (rx.abs(), ry.abs());
    let phi = rotation * (PI / 180.0);
    let (cos_p, sin_p) = (cos(phi)?, sin(phi)?);
    let dx2 = (p0.0 - p1.0) / 2.0;
    let dy2 = (p0.1 - p1.1) / 2.0;
    let x1 = cos_p * dx2 + sin_p * dy2;
    let y1 = -sin_p * dx2 + cos_p * dy2;
    let lam = div(x1 * x1, rx * rx)? + div(y1 * y1, ry * ry)?;
    if lam > 1.0 {
        let s = lam.sqrt();
        rx *= s;
        ry *= s;
    }
    let denom = rx * rx * y1 * y1 + ry * ry * x1 * x1;
    let num = pymax(0.0, rx * rx * ry * ry - denom);
    let mut coef = if denom == 0.0 { 0.0 } else { (num / denom).sqrt() };
    if denom != 0.0 && large == sweep {
        coef = -coef;
    }
    let cx1 = div(coef * rx * y1, ry)?;
    let cy1 = div(-coef * ry * x1, rx)?;
    let cx = cos_p * cx1 - sin_p * cy1 + (p0.0 + p1.0) / 2.0;
    let cy = sin_p * cx1 + cos_p * cy1 + (p0.1 + p1.1) / 2.0;

    let theta0 = angle(1.0, 0.0, div(x1 - cx1, rx)?, div(y1 - cy1, ry)?);
    let mut delta = angle(
        div(x1 - cx1, rx)?,
        div(y1 - cy1, ry)?,
        div(-x1 - cx1, rx)?,
        div(-y1 - cy1, ry)?,
    );
    if !sweep && delta > 0.0 {
        delta -= 2.0 * PI;
    } else if sweep && delta < 0.0 {
        delta += 2.0 * PI;
    }

    let rmax = pymax(rx, ry);
    let raw = if rmax > tolerance {
        let ac = clamp_unit(1.0 - div(tolerance, rmax)?).acos();
        div(delta.abs(), 2.0 * ac)?
    } else {
        8.0
    };
    let n = pymax(2.0, pymin(400.0, ceil_int(raw)?)) as usize;
    let nf = n as f64;
    for i in 1..=n {
        let th = theta0 + delta * (i as f64 / nf);
        let ex = rx * cos(th)?;
        let ey = ry * sin(th)?;
        out.push((cos_p * ex - sin_p * ey + cx, sin_p * ex + cos_p * ey + cy));
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Path data parser
// ---------------------------------------------------------------------------

struct Scanner<'a> {
    text: &'a [u8],
    pos: usize,
}

impl Scanner<'_> {
    fn skip_sep(&mut self) {
        while self.pos < self.text.len() {
            match self.text[self.pos] {
                b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c | b',' => self.pos += 1,
                _ => break,
            }
        }
    }

    fn digits(&self, from: usize) -> usize {
        let mut i = from;
        while i < self.text.len() && self.text[i].is_ascii_digit() {
            i += 1;
        }
        i
    }

    /// Matches `[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?` at the cursor.
    fn number(&mut self) -> Result<f64, ParseErr> {
        self.skip_sep();
        let t = self.text;
        let start = self.pos;
        let mut i = start;
        if i < t.len() && (t[i] == b'-' || t[i] == b'+') {
            i += 1;
        }
        let int_end = self.digits(i);
        if int_end < t.len() && t[int_end] == b'.' && self.digits(int_end + 1) > int_end + 1 {
            i = self.digits(int_end + 1);
        } else if int_end > i {
            i = int_end;
            if i < t.len() && t[i] == b'.' {
                i += 1;
            }
        } else {
            return Err(ParseErr::Syntax(ERR_MALFORMED, start));
        }
        if i < t.len() && (t[i] == b'e' || t[i] == b'E') {
            let mut j = i + 1;
            if j < t.len() && (t[j] == b'-' || t[j] == b'+') {
                j += 1;
            }
            let e_end = self.digits(j);
            if e_end > j {
                i = e_end;
            }
        }
        self.pos = i;
        let s = std::str::from_utf8(&t[start..i]).map_err(|_| Fail)?;
        s.parse::<f64>().map_err(|_| ParseErr::Arith)
    }

    fn flag(&mut self) -> Result<bool, ParseErr> {
        self.skip_sep();
        if self.pos >= self.text.len() {
            return Err(ParseErr::Syntax(ERR_FLAG, self.pos));
        }
        let c = self.text[self.pos];
        if c != b'0' && c != b'1' {
            return Err(ParseErr::Syntax(ERR_FLAG, self.pos));
        }
        self.pos += 1;
        Ok(c == b'1')
    }
}

/// One output subpath.
pub struct Sub {
    pub pts: Vec<Pt>,
    pub closed: bool,
}

struct Builder {
    subs: Vec<Sub>,
    pts: Vec<Pt>,
    closed: bool,
    kept: usize,
}

impl Builder {
    fn flush(&mut self) {
        if self.closed && self.pts.len() > 1 && dist(self.pts[0], *self.pts.last().unwrap()) < 1e-9 {
            self.pts.pop();
        }
        if self.pts.len() > 1 && self.pts.windows(2).any(|w| dist(w[0], w[1]) > 1e-9) {
            let pts = std::mem::take(&mut self.pts);
            self.kept += pts.len();
            self.subs.push(Sub { pts, closed: self.closed });
        }
        self.pts = Vec::new();
        self.closed = false;
    }
}

/// Parses path data into flattened subpaths. The text must be ASCII without
/// the control characters 0x1c-0x1f; the caller maps other whitespace and
/// digits to ASCII first.
pub fn parse_path_d(text: &[u8], tolerance: f64) -> Result<Vec<Sub>, ParseErr> {
    if text.iter().any(|&b| b >= 0x80 || (0x1c..=0x1f).contains(&b)) {
        return Err(ParseErr::Arith);
    }
    let mut sc = Scanner { text, pos: 0 };
    let mut b = Builder { subs: Vec::new(), pts: Vec::new(), closed: false, kept: 0 };
    let mut cur: Pt = (0.0, 0.0);
    let mut start: Pt = (0.0, 0.0);
    let mut prev_cubic: Option<Pt> = None;
    let mut prev_quad: Option<Pt> = None;
    let mut op: Option<u8> = None;

    loop {
        sc.skip_sep();
        if sc.pos >= text.len() {
            break;
        }
        let ch = text[sc.pos];
        if b"MmZzLlHhVvCcSsQqTtAa".contains(&ch) {
            op = Some(ch);
            sc.pos += 1;
            if ch == b'Z' || ch == b'z' {
                if !b.pts.is_empty() {
                    b.closed = true;
                    b.flush();
                }
                cur = start;
                prev_cubic = None;
                prev_quad = None;
                continue;
            }
        } else {
            match op {
                None => return Err(ParseErr::Syntax(ERR_NO_COMMAND, 0)),
                Some(b'M') => op = Some(b'L'),
                Some(b'm') => op = Some(b'l'),
                Some(b'Z') | Some(b'z') => return Err(ParseErr::Syntax(ERR_MALFORMED, sc.pos)),
                _ => {}
            }
        }
        let opc = op.unwrap();
        let rel = opc.is_ascii_lowercase();
        let up = opc.to_ascii_uppercase();
        if up != b'M' && b.pts.is_empty() {
            b.pts = vec![cur];
        }
        let off = |c: Pt, x: f64, y: f64| if rel { (c.0 + x, c.1 + y) } else { (x, y) };

        match up {
            b'M' => {
                let x = sc.number()?;
                let y = sc.number()?;
                cur = off(cur, x, y);
                b.flush();
                b.pts = vec![cur];
                start = cur;
                prev_cubic = None;
                prev_quad = None;
            }
            b'L' => {
                let x = sc.number()?;
                let y = sc.number()?;
                cur = off(cur, x, y);
                b.pts.push(cur);
                prev_cubic = None;
                prev_quad = None;
            }
            b'H' => {
                let x = sc.number()?;
                cur = if rel { (cur.0 + x, cur.1) } else { (x, cur.1) };
                b.pts.push(cur);
                prev_cubic = None;
                prev_quad = None;
            }
            b'V' => {
                let y = sc.number()?;
                cur = if rel { (cur.0, cur.1 + y) } else { (cur.0, y) };
                b.pts.push(cur);
                prev_cubic = None;
                prev_quad = None;
            }
            b'C' => {
                let (x1, y1) = (sc.number()?, sc.number()?);
                let (x2, y2) = (sc.number()?, sc.number()?);
                let (x, y) = (sc.number()?, sc.number()?);
                let c1 = off(cur, x1, y1);
                let c2 = off(cur, x2, y2);
                let e = off(cur, x, y);
                cubic(cur, c1, c2, e, tolerance, &mut b.pts)?;
                prev_cubic = Some(c2);
                prev_quad = None;
                cur = e;
            }
            b'S' => {
                let (x2, y2) = (sc.number()?, sc.number()?);
                let (x, y) = (sc.number()?, sc.number()?);
                let c2 = off(cur, x2, y2);
                let e = off(cur, x, y);
                let c1 = match prev_cubic {
                    Some(p) => (2.0 * cur.0 - p.0, 2.0 * cur.1 - p.1),
                    None => cur,
                };
                cubic(cur, c1, c2, e, tolerance, &mut b.pts)?;
                prev_cubic = Some(c2);
                prev_quad = None;
                cur = e;
            }
            b'Q' => {
                let (x1, y1) = (sc.number()?, sc.number()?);
                let (x, y) = (sc.number()?, sc.number()?);
                let c = off(cur, x1, y1);
                let e = off(cur, x, y);
                quadratic(cur, c, e, tolerance, &mut b.pts)?;
                prev_quad = Some(c);
                prev_cubic = None;
                cur = e;
            }
            b'T' => {
                let (x, y) = (sc.number()?, sc.number()?);
                let e = off(cur, x, y);
                let c = match prev_quad {
                    Some(p) => (2.0 * cur.0 - p.0, 2.0 * cur.1 - p.1),
                    None => cur,
                };
                quadratic(cur, c, e, tolerance, &mut b.pts)?;
                prev_quad = Some(c);
                prev_cubic = None;
                cur = e;
            }
            b'A' => {
                let (rx, ry, rot) = (sc.number()?, sc.number()?, sc.number()?);
                let large = sc.flag()?;
                let sweep = sc.flag()?;
                let (x, y) = (sc.number()?, sc.number()?);
                let e = off(cur, x, y);
                arc(cur, rx, ry, rot, large, sweep, e, tolerance, &mut b.pts)?;
                cur = e;
                prev_cubic = None;
                prev_quad = None;
            }
            _ => return Err(ParseErr::Arith),
        }
        if b.pts.is_empty() {
            b.pts = vec![cur];
        }
        // One command adds at most a few hundred points, so this bounds memory.
        if b.kept + b.pts.len() > MAX_PATH_POINTS {
            return Err(ParseErr::Syntax(ERR_TOO_MANY, sc.pos));
        }
    }
    b.flush();
    Ok(b.subs)
}

// ---------------------------------------------------------------------------
// DXF bulge arcs
// ---------------------------------------------------------------------------

fn bulge_arc(p0: Pt, p1: Pt, bulge: f64, tolerance: f64, out: &mut Vec<Pt>) -> Res<()> {
    if bulge == 0.0 {
        out.push(p1);
        return Ok(());
    }
    finite(&[p0, p1, (bulge, tolerance)])?;
    let chord = dist(p0, p1);
    if chord == 0.0 {
        out.push(p1);
        return Ok(());
    }
    let theta = 4.0 * bulge.atan();
    let radius = div(chord, 2.0 * (theta.abs() / 2.0).sin())?;
    let ac = clamp_unit(1.0 - div(tolerance, radius)?).acos();
    let n = pymax(2.0, pymin(200.0, ceil_int(div(theta.abs(), 2.0 * ac)?)?)) as usize;
    let mx = (p0.0 + p1.0) / 2.0;
    let my = (p0.1 + p1.1) / 2.0;
    let dx = p1.0 - p0.0;
    let dy = p1.1 - p0.1;
    let h = radius * cos(theta / 2.0)?;
    let cx = mx - div(h * dy, chord)?;
    let cy = my + div(h * dx, chord)?;
    let a0 = (p0.1 - cy).atan2(p0.0 - cx);
    let nf = n as f64;
    for i in 1..=n {
        let a = a0 + theta * (i as f64 / nf);
        out.push((cx + radius * cos(a)?, cy + radius * sin(a)?));
    }
    Ok(())
}

/// Expands bulge segments to points. `bulges` may be shorter than the segment
/// count; missing entries are zero.
pub fn expand_bulges(pts: &[Pt], bulges: &[f64], closed: bool, tolerance: f64) -> Result<Vec<Pt>, ParseErr> {
    if pts.is_empty() {
        return Err(ParseErr::Arith);
    }
    let mut out = vec![pts[0]];
    let mut pairs: Vec<(Pt, Pt)> = pts.windows(2).map(|w| (w[0], w[1])).collect();
    if closed {
        pairs.push((pts[pts.len() - 1], pts[0]));
    }
    for (idx, (a, b)) in pairs.into_iter().enumerate() {
        let bulge = bulges.get(idx).copied().unwrap_or(0.0);
        bulge_arc(a, b, bulge, tolerance, &mut out)?;
        if out.len() > MAX_PATH_POINTS {
            return Err(ParseErr::Syntax(ERR_TOO_MANY, idx));
        }
    }
    if closed && out.len() > 1 && dist(out[0], out[out.len() - 1]) < 1e-9 {
        out.pop();
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// C ABI
// ---------------------------------------------------------------------------

fn publish(buf: Vec<f64>, out_ptr: *mut *mut f64, out_len: *mut usize) {
    let boxed = buf.into_boxed_slice();
    let len = boxed.len();
    let raw = Box::into_raw(boxed) as *mut f64;
    unsafe {
        *out_ptr = raw;
        *out_len = len;
    }
}

/// Parses path data, applies `matrix` and publishes the result in the layout
/// of `cutline_svgpath_parse`.
///
/// # Safety
///
/// `out_ptr` and `out_len` must be valid for writes.
unsafe fn parse_into(
    text: &[u8],
    tolerance: f64,
    matrix: Option<[f64; 6]>,
    out_ptr: *mut *mut f64,
    out_len: *mut usize,
) -> i32 {
    let mut subs = match parse_path_d(text, tolerance) {
        Ok(subs) => subs,
        Err(ParseErr::Syntax(code, offset)) => {
            unsafe { *out_len = offset };
            return code;
        }
        Err(ParseErr::Arith) => return 0,
    };
    let total: usize = subs.iter().map(|s| 2 + 2 * s.pts.len()).sum::<usize>() + 1;
    let mut buf = Vec::with_capacity(total);
    buf.push(subs.len() as f64);
    for s in &mut subs {
        let mut flags = if s.closed { 1.0 } else { 0.0 };
        if let Some([a, b, c, d, e, f]) = matrix {
            for p in &mut s.pts {
                *p = (a * p.0 + c * p.1 + e, b * p.0 + d * p.1 + f);
            }
            if finite(&s.pts).is_err() {
                flags += 2.0;
            }
        }
        buf.push(flags);
        buf.push(s.pts.len() as f64);
        for p in &s.pts {
            buf.push(p.0);
            buf.push(p.1);
        }
    }
    publish(buf, out_ptr, out_len);
    1
}

/// Parses SVG path data. Returns 1 on success, 0 when a value cannot be
/// flattened (or an argument is invalid), and a negative `ERR_*` code for a
/// syntax error or `ERR_TOO_MANY`, with the character offset written to `*out_len`. On success `*out_ptr` holds `*out_len` doubles laid out
/// as `[n_subpaths, (closed, n_points, x0, y0, x1, y1, ...)*]`; release it with
/// `cutline_svgpath_free`.
///
/// # Safety
///
/// `text_ptr` must point to `text_len` readable bytes (or be null with length
/// 0). `out_ptr` and `out_len` must be valid for writes.
#[no_mangle]
pub unsafe extern "C" fn cutline_svgpath_parse(
    text_ptr: *const u8,
    text_len: usize,
    tolerance: f64,
    out_ptr: *mut *mut f64,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_ptr.is_null() || out_len.is_null() || (text_ptr.is_null() && text_len > 0) {
            return 0;
        }
        let text: &[u8] = if text_len == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(text_ptr, text_len) }
        };
        unsafe { parse_into(text, tolerance, None, out_ptr, out_len) }
    })
}

/// As `cutline_svgpath_parse`, with every point mapped through the affine
/// transform `matrix` (a, b, c, d, e, f) after flattening. In this result 2 is
/// added to the closed value of a subpath that has a non-finite coordinate.
///
/// # Safety
///
/// As `cutline_svgpath_parse`; `matrix` must be null or point to 6 doubles.
#[no_mangle]
pub unsafe extern "C" fn cutline_svgpath_parse_transformed(
    text_ptr: *const u8,
    text_len: usize,
    tolerance: f64,
    matrix: *const f64,
    out_ptr: *mut *mut f64,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_ptr.is_null() || out_len.is_null() || matrix.is_null() || (text_ptr.is_null() && text_len > 0) {
            return 0;
        }
        let text: &[u8] = if text_len == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(text_ptr, text_len) }
        };
        let matrix = unsafe { std::ptr::read_unaligned(matrix as *const [f64; 6]) };
        unsafe { parse_into(text, tolerance, Some(matrix), out_ptr, out_len) }
    })
}

/// Flattens DXF bulge segments for one polyline. Returns 1 on success, 0
/// when a value cannot be flattened, and `ERR_TOO_MANY` when the result would
/// exceed `MAX_PATH_POINTS`. On success `*out_ptr` holds `2 * n`
/// doubles; release it with `cutline_svgpath_free`.
///
/// # Safety
///
/// `pts_ptr` must point to `2 * n_pts` doubles and `bulges_ptr` to `n_bulges`
/// doubles (either may be null with length 0). `out_ptr` and `out_len` must be
/// valid for writes.
#[no_mangle]
pub unsafe extern "C" fn cutline_svgpath_expand_bulges(
    pts_ptr: *const f64,
    n_pts: usize,
    bulges_ptr: *const f64,
    n_bulges: usize,
    closed: i32,
    tolerance: f64,
    out_ptr: *mut *mut f64,
    out_len: *mut usize,
) -> i32 {
    crate::ffi_guard(0, || {
        if out_ptr.is_null()
            || out_len.is_null()
            || (pts_ptr.is_null() && n_pts > 0)
            || (bulges_ptr.is_null() && n_bulges > 0)
        {
            return 0;
        }
        let Some(n_coords) = n_pts.checked_mul(2) else {
            return 0;
        };
        let flat: &[f64] = if n_pts == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(pts_ptr, n_coords) }
        };
        let bulges: &[f64] = if n_bulges == 0 {
            &[]
        } else {
            unsafe { slice::from_raw_parts(bulges_ptr, n_bulges) }
        };
        let pts: Vec<Pt> = flat.chunks_exact(2).map(|c| (c[0], c[1])).collect();
        let out = match expand_bulges(&pts, bulges, closed != 0, tolerance) {
            Ok(out) => out,
            Err(ParseErr::Syntax(code, _)) => return code,
            Err(ParseErr::Arith) => return 0,
        };
        let mut buf = Vec::with_capacity(2 * out.len());
        for p in &out {
            buf.push(p.0);
            buf.push(p.1);
        }
        publish(buf, out_ptr, out_len);
        1
    })
}

/// Releases a buffer returned by this module.
///
/// # Safety
///
/// `ptr` and `len` must be exactly the values written by a successful call to
/// a `cutline_svgpath_*` function, and must be freed once.
#[no_mangle]
pub unsafe extern "C" fn cutline_svgpath_free(ptr: *mut f64, len: usize) {
    crate::ffi_guard((), || {
        if ptr.is_null() {
            return;
        }
        unsafe {
            drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(ptr, len)));
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_compact_numbers() {
        let subs = parse_path_d(b"M.5.5-1-2l1e-3,2", 0.1).unwrap();
        assert_eq!(subs.len(), 1);
        assert_eq!(subs[0].pts[0], (0.5, 0.5));
        assert_eq!(subs[0].pts[1], (-1.0, -2.0));
    }

    #[test]
    fn rejects_malformed_and_non_ascii() {
        assert!(matches!(parse_path_d(b"M 0 0 L 1", 0.1), Err(ParseErr::Syntax(ERR_MALFORMED, 9))));
        assert!(matches!(parse_path_d(b"1 2", 0.1), Err(ParseErr::Syntax(ERR_NO_COMMAND, 0))));
        assert!(matches!(parse_path_d(b"M0 0 z 1 2", 0.1), Err(ParseErr::Syntax(ERR_MALFORMED, 7))));
        assert!(matches!(parse_path_d(b"M0 0 A5 5 0 2 1 1 1", 0.1), Err(ParseErr::Syntax(ERR_FLAG, 12))));
        assert!(parse_path_d("M0 0 L\u{a0}1 1".as_bytes(), 0.1).is_err());
        let many = b"M0 0".iter().copied().chain(b" L1 1 L0 0".repeat(MAX_PATH_POINTS / 2 + 1)).collect::<Vec<u8>>();
        assert!(matches!(parse_path_d(&many, 0.1), Err(ParseErr::Syntax(ERR_TOO_MANY, _))));
        let fits = b"M0 0".iter().copied().chain(b" L1 1 L0 0".repeat(MAX_PATH_POINTS / 2 - 1)).collect::<Vec<u8>>();
        assert_eq!(parse_path_d(&fits, 0.1).unwrap()[0].pts.len(), MAX_PATH_POINTS - 1);
    }

    #[test]
    fn closed_square_drops_duplicate_end() {
        let subs = parse_path_d(b"M0 0 L1 0 L1 1 L0 0 Z", 0.1).unwrap();
        assert!(subs[0].closed);
        assert_eq!(subs[0].pts.len(), 3);
    }

    #[test]
    fn neumaier_sum_matches_python_example() {
        assert_eq!(py_sum(&[0.1, 0.2, 0.3]), 0.6);
    }

    #[test]
    fn large_span_subpath_is_kept() {
        let subs = parse_path_d(b"M0 0 L5e307 0", 0.1).unwrap();
        assert_eq!(subs.len(), 1);
        assert_eq!(subs[0].pts, vec![(0.0, 0.0), (5e307, 0.0)]);
    }
}

#[cfg(test)]
mod hostile_tests {
    use super::*;
    use std::ptr;

    #[test]
    fn null_overflow_and_non_finite_inputs_return_zero() {
        let mut out: *mut f64 = ptr::null_mut();
        let mut len = 0usize;
        let pts = [0.0_f64, 0.0, 1.0, 0.0];
        let bulges = [1.0_f64];
        unsafe {
            assert_eq!(cutline_svgpath_parse(ptr::null(), 4, 0.1, &mut out, &mut len), 0);
            assert_eq!(cutline_svgpath_parse(b"M0 0".as_ptr(), 4, 0.1, ptr::null_mut(), &mut len), 0);
            assert_eq!(cutline_svgpath_parse_transformed(b"M0 0".as_ptr(), 4, 0.1, ptr::null(), &mut out, &mut len), 0);
            assert_eq!(cutline_svgpath_parse(b"M0 0 C1 1 2 2 3 3".as_ptr(), 17, f64::NAN, &mut out, &mut len), 0);
            assert_eq!(cutline_svgpath_parse(b"M0 0 A1e308 1e308 0 1 1 1e308 0".as_ptr(), 31, 0.1, &mut out, &mut len), 0);
            assert_eq!(
                cutline_svgpath_expand_bulges(pts.as_ptr(), usize::MAX, bulges.as_ptr(), 1, 0, 0.1, &mut out, &mut len),
                0
            );
            assert_eq!(
                cutline_svgpath_expand_bulges(pts.as_ptr(), 2, [f64::NAN].as_ptr(), 1, 0, 0.1, &mut out, &mut len),
                0
            );
            assert_eq!(
                cutline_svgpath_expand_bulges(pts.as_ptr(), 2, bulges.as_ptr(), 1, 0, f64::INFINITY, &mut out, &mut len),
                0
            );
            assert!(out.is_null());
            // Tiny tolerance is capped at 200 steps per arc.
            assert_eq!(
                cutline_svgpath_expand_bulges(pts.as_ptr(), 2, bulges.as_ptr(), 1, 0, 1e-12, &mut out, &mut len),
                1
            );
            assert_eq!(len, 2 * 201);
            cutline_svgpath_free(out, len);
            // 10,000 half-circle bulges at 200 steps each exceed MAX_PATH_POINTS.
            let many: Vec<f64> = (0..10_000).flat_map(|i| [i as f64, 0.0]).collect();
            let ones = vec![1.0_f64; 10_000];
            out = ptr::null_mut();
            assert_eq!(
                cutline_svgpath_expand_bulges(many.as_ptr(), 10_000, ones.as_ptr(), 10_000, 0, 1e-12, &mut out, &mut len),
                ERR_TOO_MANY
            );
            assert!(out.is_null());
        }
    }
}
