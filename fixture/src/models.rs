//! Deterministic stand-ins for two model response formats. Only this file
//! knows about the formats. Neither stand-in sees fixture positions or events.
use glide_core::Point;
use glide_core::adapters::{GridJson, PixelText};
use glide_core::provider::{Failure, Provider, Request};
use std::sync::Arc;

pub fn providers() -> [(&'static str, Arc<dyn Provider>); 2] {
    [
        ("pixel text", Arc::new(PixelText(text))),
        ("grid JSON", Arc::new(GridJson(json))),
    ]
}

fn text(input: &Request<'_>) -> Result<String, Failure> {
    Ok(match locate(input.width, input.height, input.rgb) {
        None => "NOOP".to_owned(),
        Some(Point { x, y }) => format!("CLICK {x} {y}"),
    })
}

fn json(input: &Request<'_>) -> Result<String, Failure> {
    let grid = |v: u16, size: u16| (u32::from(v) * 1000 + u32::from(size) / 2) / u32::from(size);
    Ok(match locate(input.width, input.height, input.rgb) {
        None => r#"{"op":"abstain"}"#.to_owned(),
        Some(Point { x, y }) => format!(
            r#"{{"op":"click","x":{},"y":{}}}"#,
            grid(x, input.width),
            grid(y, input.height)
        ),
    })
}

fn locate(width: u16, height: u16, rgb: &[u8]) -> Option<Point> {
    let (mut left, mut top, mut right, mut bottom) = (width, height, 0, 0);
    let mut count = 0usize;
    for (y, row) in rgb.chunks_exact(usize::from(width) * 3).enumerate() {
        for (x, pixel) in row.as_chunks::<3>().0.iter().enumerate() {
            if pixel[2] > 200 && pixel[0] < 50 && pixel[1] < 50 {
                left = left.min(x as u16);
                top = top.min(y as u16);
                right = right.max(x as u16);
                bottom = bottom.max(y as u16);
                count += 1;
            }
        }
    }
    // Abstain on missing or ambiguous targets instead of clicking between them.
    if count == 0 || count != usize::from(right - left + 1) * usize::from(bottom - top + 1) {
        return None;
    }
    Some(Point {
        x: left + (right - left).div_ceil(2),
        y: top + (bottom - top).div_ceil(2),
    })
}

#[test]
fn missing_or_ambiguous_button_yields_no_action() {
    assert_eq!(locate(3, 1, &[0; 9]), None);
    assert_eq!(locate(3, 1, &[0, 0, 255, 0, 0, 0, 0, 0, 255]), None);
    assert_eq!(
        locate(3, 1, &[0, 0, 0, 0, 0, 255, 0, 0, 0]),
        Some(Point { x: 1, y: 0 })
    );
}
