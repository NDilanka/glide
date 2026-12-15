//! Strict, offline response adapters. The supplied callable provides the native
//! response, so deterministic recordings and local implementations use the same path.
use crate::Point;
use crate::provider::{Capabilities, Failure, Proposal, Provider, Request};
use serde::Deserialize;

const MAX_RESPONSE: usize = 1024;

/// One pixel command, for example "CLICK 18 42" or "NOOP".
pub struct PixelText<F>(pub F);

impl<F> Provider for PixelText<F>
where
    F: Fn(&Request<'_>) -> Result<String, Failure> + Send + Sync,
{
    fn capabilities(&self) -> Capabilities {
        Capabilities::LOCAL_GROUNDING
    }
    fn infer(&self, input: &Request<'_>) -> Result<Proposal, Failure> {
        let raw = (self.0)(input)?;
        if raw.len() > MAX_RESPONSE {
            return Err(Failure::InvalidResponse);
        }
        let number = |s: &str| {
            if !s.bytes().all(|b| b.is_ascii_digit()) {
                return Err(Failure::InvalidResponse);
            }
            s.parse::<u16>().map_err(|_| Failure::InvalidResponse)
        };
        let mut words = raw.split_ascii_whitespace();
        match (words.next(), words.next(), words.next(), words.next()) {
            (Some("NOOP"), None, None, None) => Ok(Proposal::Abstain),
            (Some("CLICK"), Some(x), Some(y), None) => Ok(Proposal::Click(Point {
                x: number(x)?,
                y: number(y)?,
            })),
            _ => Err(Failure::InvalidResponse),
        }
    }
}

/// One JSON object with integer coordinates on a 0..=1000 grid.
pub struct GridJson<F>(pub F);

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Reply {
    Click { x: u16, y: u16 },
    Abstain {},
}

impl<F> Provider for GridJson<F>
where
    F: Fn(&Request<'_>) -> Result<String, Failure> + Send + Sync,
{
    fn capabilities(&self) -> Capabilities {
        Capabilities::LOCAL_GROUNDING
    }
    fn infer(&self, input: &Request<'_>) -> Result<Proposal, Failure> {
        let raw = (self.0)(input)?;
        if raw.len() > MAX_RESPONSE {
            return Err(Failure::InvalidResponse);
        }
        let scale = |v: u16, len: u16| {
            if v > 1000 {
                return Err(Failure::InvalidResponse);
            }
            // Round to nearest physical pixel. The far edge maps to the final pixel.
            Ok(((u32::from(v) * u32::from(len) + 500) / 1000).min(u32::from(len) - 1) as u16)
        };
        match serde_json::from_str(&raw).map_err(|_| Failure::InvalidResponse)? {
            Reply::Click { x, y } => Ok(Proposal::Click(Point {
                x: scale(x, input.width)?,
                y: scale(y, input.height)?,
            })),
            Reply::Abstain {} => Ok(Proposal::Abstain),
        }
    }
}
