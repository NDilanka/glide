//! Exact RGB change bounds and crops for permitted captures.

use crate::{Access, Capture, Denied, Point, Surface};

const RGB_BYTES: usize = 3;

/// A half-open rectangle in surface-local pixels.
#[derive(Debug, Copy, Clone, PartialEq, Eq)]
pub struct Rect {
    pub x: u16,
    pub y: u16,
    pub width: u16,
    pub height: u16,
}

impl Rect {
    pub fn full(surface: Surface) -> Self {
        Self {
            x: 0,
            y: 0,
            width: surface.width,
            height: surface.height,
        }
    }

    fn right(self) -> u32 {
        u32::from(self.x) + u32::from(self.width)
    }

    fn bottom(self) -> u32 {
        u32::from(self.y) + u32::from(self.height)
    }

    pub fn contains(self, point: Point) -> bool {
        point.x >= self.x
            && point.y >= self.y
            && u32::from(point.x) < self.right()
            && u32::from(point.y) < self.bottom()
    }

    /// Enclose two rectangles from the same surface, ignoring an empty operand.
    pub fn union(self, other: Self) -> Self {
        if other.area() == 0 {
            return self;
        }
        if self.area() == 0 {
            return other;
        }
        let x = self.x.min(other.x);
        let y = self.y.min(other.y);
        Self {
            x,
            y,
            width: u16::try_from(self.right().max(other.right()) - u32::from(x))
                .unwrap_or(u16::MAX),
            height: u16::try_from(self.bottom().max(other.bottom()) - u32::from(y))
                .unwrap_or(u16::MAX),
        }
    }

    pub fn padded(self, pad: u16, surface: Surface) -> Self {
        let x = self.x.saturating_sub(pad).min(surface.width);
        let y = self.y.saturating_sub(pad).min(surface.height);
        let right = self
            .x
            .saturating_add(self.width)
            .saturating_add(pad)
            .min(surface.width);
        let bottom = self
            .y
            .saturating_add(self.height)
            .saturating_add(pad)
            .min(surface.height);
        Self {
            x,
            y,
            width: right - x,
            height: bottom - y,
        }
    }

    /// Map an in-crop pixel to surface-local coordinates.
    pub fn to_surface(self, local: Point) -> Option<Point> {
        if local.x >= self.width || local.y >= self.height {
            return None;
        }
        Some(Point {
            x: self.x.checked_add(local.x)?,
            y: self.y.checked_add(local.y)?,
        })
    }

    pub fn area(self) -> usize {
        usize::from(self.width) * usize::from(self.height)
    }
}

pub(crate) fn validate_frame(frame: &Capture) -> Result<(), Denied> {
    match frame.access {
        Access::Protected => return Err(Denied::Protected),
        Access::FocusLost => return Err(Denied::FocusLost),
        Access::PermissionLost => return Err(Denied::PermissionLost),
        Access::Allowed => {}
    }
    let surface = frame.surface;
    if surface.width == 0
        || surface.height == 0
        || surface.stride < usize::from(surface.width) * RGB_BYTES
        || surface.stride.checked_mul(usize::from(surface.height)) != Some(frame.rgb.len())
    {
        return Err(Denied::InvalidFrame);
    }
    Ok(())
}

/// Fast equality check for frames that already passed access and layout checks.
/// Defer finding the precise damage bounds until a worker actually needs them.
pub(crate) fn same_pixels(a: &Capture, b: &Capture) -> bool {
    let s = a.surface;
    debug_assert_eq!(s, b.surface);
    let width = usize::from(s.width) * RGB_BYTES;
    if width == s.stride {
        return a.rgb == b.rgb;
    }
    a.rgb
        .chunks_exact(s.stride)
        .zip(b.rgb.chunks_exact(s.stride))
        .all(|(a, b)| a[..width] == b[..width])
}

/// Find the smallest rectangle containing every changed pixel, ignoring row padding.
/// A surface change invalidates the previous view and returns the entire current surface.
pub fn changes(previous: &Capture, current: &Capture) -> Result<Option<Rect>, Denied> {
    validate_frame(previous)?;
    validate_frame(current)?;
    let surface = current.surface;
    if previous.surface != surface {
        return Ok(Some(Rect::full(surface)));
    }

    let row_bytes = usize::from(surface.width) * RGB_BYTES;
    let before_rows = previous.rgb.chunks_exact(surface.stride);
    let after_rows = current.rgb.chunks_exact(surface.stride);
    let mut bounds: Option<Rect> = None;
    for (y, (before, after)) in before_rows.zip(after_rows).enumerate() {
        let before = &before[..row_bytes];
        let after = &after[..row_bytes];
        if before == after {
            continue;
        }

        let mut pixels = before
            .as_chunks::<RGB_BYTES>()
            .0
            .iter()
            .zip(after.as_chunks::<RGB_BYTES>().0)
            .enumerate();
        let Some((left, _)) = pixels.find(|(_, (a, b))| a != b) else {
            continue;
        };
        let right = pixels.rfind(|(_, (a, b))| a != b).map_or(left, |(i, _)| i);
        let row = Rect {
            x: left as u16,
            y: y as u16,
            width: (right - left + 1) as u16,
            height: 1,
        };
        bounds = Some(bounds.map_or(row, |rect| rect.union(row)));
    }
    Ok(bounds)
}

/// Copy a nonempty, in-bounds crop into tightly packed RGB rows.
pub fn pack(frame: &Capture, region: Rect) -> Result<Vec<u8>, Denied> {
    validate_frame(frame)?;
    let surface = frame.surface;
    if region.area() == 0
        || region.right() > u32::from(surface.width)
        || region.bottom() > u32::from(surface.height)
    {
        return Err(Denied::OutOfBounds);
    }

    let size = region
        .area()
        .checked_mul(RGB_BYTES)
        .ok_or(Denied::InvalidFrame)?;
    let mut packed = Vec::new();
    packed
        .try_reserve_exact(size)
        .map_err(|_| Denied::InvalidFrame)?;
    let start = usize::from(region.x) * RGB_BYTES;
    let end = start + usize::from(region.width) * RGB_BYTES;
    for row in frame
        .rgb
        .chunks_exact(surface.stride)
        .skip(usize::from(region.y))
        .take(usize::from(region.height))
    {
        packed.extend_from_slice(&row[start..end]);
    }
    Ok(packed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Instant;

    fn rect(x: u16, y: u16, width: u16, height: u16) -> Rect {
        Rect {
            x,
            y,
            width,
            height,
        }
    }

    fn capture(width: u16, height: u16, stride: usize) -> Capture {
        Capture {
            surface: Surface {
                window: 1,
                generation: 1,
                origin: (-80, 200),
                width,
                height,
                stride,
            },
            access: Access::Allowed,
            captured_at: Instant::now(),
            rgb: vec![0; stride * usize::from(height)],
        }
    }

    #[test]
    fn changes_tracks_one_rgb_channel_at_the_bottom_right_and_ignores_padding() {
        let before = capture(4, 2, 15);
        let mut after = capture(4, 2, 15);
        after.rgb[12..15].fill(255);
        after.rgb[27..30].fill(255);
        assert_eq!(changes(&before, &after), Ok(None));

        after.rgb[26] = 1;
        assert_eq!(changes(&before, &after), Ok(Some(rect(3, 1, 1, 1))));
    }

    #[test]
    fn changes_refreshes_the_entire_view_after_a_surface_change() {
        let before = capture(4, 2, 12);
        let mut moved = capture(4, 2, 12);
        moved.surface.origin.1 += 1;
        let mut regenerated = capture(4, 2, 12);
        regenerated.surface.generation += 1;
        let mut other_window = capture(4, 2, 12);
        other_window.surface.window += 1;

        for current in [
            moved,
            regenerated,
            other_window,
            capture(4, 2, 13),
            capture(4, 3, 12),
            capture(3, 2, 12),
        ] {
            assert_eq!(
                changes(&before, &current),
                Ok(Some(Rect::full(current.surface)))
            );
        }
    }

    #[test]
    fn changes_matches_reference_for_every_pair_of_small_pixel_patterns() {
        let mut frames = Vec::new();
        for mask in 0..64 {
            let mut frame = capture(3, 2, 10);
            for y in 0..2 {
                for x in 0..3 {
                    let bit = y * 3 + x;
                    if mask & (1 << bit) != 0 {
                        frame.rgb[y * 10 + x * 3 + bit % 3] = 255;
                    }
                }
                frame.rgb[y * 10 + 9] = mask as u8;
            }
            frames.push(frame);
        }

        for (a, before) in frames.iter().enumerate() {
            for (b, after) in frames.iter().enumerate() {
                let changed: Vec<_> = (0..6).filter(|bit| (a ^ b) & (1 << bit) != 0).collect();
                let expected = changed.iter().map(|bit| bit % 3).min().map(|x| {
                    let y = changed.iter().map(|bit| bit / 3).min().unwrap();
                    let right = changed.iter().map(|bit| bit % 3).max().unwrap();
                    let bottom = changed.iter().map(|bit| bit / 3).max().unwrap();
                    rect(x, y, right - x + 1, bottom - y + 1)
                });
                assert_eq!(
                    changes(before, after),
                    Ok(expected),
                    "masks {a:#08b} and {b:#08b}"
                );
            }
        }
    }

    #[test]
    fn pack_copies_only_the_requested_pixels_in_row_order() {
        let mut frame = capture(3, 3, 11);
        frame.rgb = (0..33).collect();
        assert_eq!(
            pack(&frame, rect(1, 1, 2, 2)),
            Ok(vec![14, 15, 16, 17, 18, 19, 25, 26, 27, 28, 29, 30]),
        );
        assert_eq!(pack(&frame, rect(2, 2, 1, 1)), Ok(vec![28, 29, 30]));
    }

    #[test]
    fn vision_rejects_unpermitted_frames_even_when_their_geometry_differs() {
        let before = capture(3, 2, 9);
        let mut after = capture(2, 2, 6);
        for (access, denied) in [
            (Access::Protected, Denied::Protected),
            (Access::FocusLost, Denied::FocusLost),
            (Access::PermissionLost, Denied::PermissionLost),
        ] {
            after.access = access;
            assert_eq!(changes(&before, &after), Err(denied));
            assert_eq!(changes(&after, &before), Err(denied));
            assert_eq!(pack(&after, Rect::full(after.surface)), Err(denied));
        }
    }

    #[test]
    fn vision_rejects_malformed_frames_and_crops() {
        let frame = capture(2, 2, 6);
        let mut overflow = capture(2, 2, 6);
        overflow.surface.stride = usize::MAX;
        let mut short = capture(2, 2, 6);
        short.rgb.pop();
        let mut extra = capture(2, 2, 6);
        extra.rgb.push(0);

        for invalid in [
            capture(0, 2, 6),
            capture(2, 0, 6),
            capture(3, 2, 6),
            short,
            extra,
            overflow,
        ] {
            assert_eq!(changes(&frame, &invalid), Err(Denied::InvalidFrame));
            assert_eq!(changes(&invalid, &frame), Err(Denied::InvalidFrame));
            assert_eq!(
                pack(&invalid, Rect::full(invalid.surface)),
                Err(Denied::InvalidFrame)
            );
        }
        for crop in [
            rect(0, 0, 0, 2),
            rect(0, 0, 2, 0),
            rect(1, 1, 2, 1),
            rect(1, 1, 1, 2),
            rect(u16::MAX, 0, 2, 1),
        ] {
            assert_eq!(pack(&frame, crop), Err(Denied::OutOfBounds));
        }
    }

    #[test]
    fn rectangles_use_half_open_surface_local_coordinates_at_the_edges() {
        let frame = capture(8, 6, 24);
        let region = rect(4, 2, 4, 4);
        let bottom_right = Point { x: 7, y: 5 };
        assert!(region.contains(bottom_right));
        assert!(!region.contains(Point { x: 3, y: 5 }));
        assert!(!region.contains(Point { x: 7, y: 6 }));
        assert!(!region.contains(Point { x: 8, y: 5 }));
        assert_eq!(region.to_surface(Point { x: 3, y: 3 }), Some(bottom_right));
        assert_eq!(region.to_surface(Point { x: 4, y: 3 }), None);
        assert_eq!(region.to_surface(Point { x: 3, y: 4 }), None);
        assert_eq!(region.padded(1, frame.surface), rect(3, 1, 5, 5));
        assert_eq!(
            region.padded(u16::MAX, frame.surface),
            Rect::full(frame.surface)
        );
        assert_eq!(region.union(rect(1, 1, 1, 1)), rect(1, 1, 7, 5));
        assert_eq!(region.union(rect(0, 0, 0, 0)), region);
        assert_eq!(region.area(), 16);

        let max_edge = rect(u16::MAX - 1, u16::MAX - 1, 1, 1);
        let large_surface = Surface {
            width: u16::MAX,
            height: u16::MAX,
            ..frame.surface
        };
        assert_eq!(
            max_edge.padded(1, large_surface),
            rect(u16::MAX - 2, u16::MAX - 2, 2, 2)
        );
        assert_eq!(max_edge.union(rect(0, 0, 1, 1)), Rect::full(large_surface));
        assert_eq!(
            rect(u16::MAX, 0, 2, 1).to_surface(Point { x: 1, y: 0 }),
            None
        );
    }
}
