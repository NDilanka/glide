//! Local control for a single authorized surface.

pub mod adapters;
pub mod app_scope;
pub mod provider;
pub mod stream;
pub mod vision;
pub mod wire;

use std::sync::{
    Arc,
    atomic::{AtomicU64, Ordering},
};
use std::time::{Duration, Instant};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Point {
    pub x: u16,
    pub y: u16,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Surface {
    pub window: u32,
    pub generation: u64,
    pub origin: (i32, i32),
    pub width: u16,
    pub height: u16,
    pub stride: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Access {
    Allowed,
    Protected,
    FocusLost,
    PermissionLost,
}

/// Filled only by a trusted local backend. Timestamp before starting capture.
pub struct Capture {
    pub surface: Surface,
    pub access: Access,
    pub captured_at: Instant,
    pub rgb: Vec<u8>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Denied {
    Paused,
    Revoked,
    Protected,
    FocusLost,
    PermissionLost,
    WrongWindow,
    GeometryChanged,
    InvalidFrame,
    StaleFrame,
    Expired,
    OutOfBounds,
    PixelsChanged,
    AlreadyConsumed,
    BackendLost,
}

impl std::fmt::Display for Denied {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}
impl std::error::Error for Denied {}

/// The actor receives read-only pixels and geometry, with no handle to input.
pub trait Actor {
    fn locate(&self, surface: Surface, rgb: &[u8]) -> Option<Point>;
}

pub struct Observation {
    stop: Stop,
    frame: Arc<Capture>,
    epoch: u64,
    frame_id: u64,
}

impl Observation {
    pub fn frame_id(&self) -> u64 {
        self.frame_id
    }

    /// The runtime, not the actor, binds a proposal to its source observation.
    pub fn propose(&self, actor: &impl Actor) -> Option<Click> {
        if self.stop.generation() != self.epoch {
            return None;
        }
        let point = actor.locate(self.frame.surface, &self.frame.rgb)?;
        Some(self.bind(point))
    }

    fn bind(&self, point: Point) -> Click {
        Click {
            frame: self.frame.clone(),
            epoch: self.epoch,
            id: self.frame_id,
            point,
        }
    }
}

/// One proposal per observation, so the frame ID also serves as the action ID.
#[derive(Clone)]
pub struct Click {
    frame: Arc<Capture>,
    epoch: u64,
    id: u64,
    point: Point,
}

/// Independent of the actor and its work queue. All existing permits become invalid.
#[derive(Clone, Default)]
pub struct Stop(Arc<AtomicU64>);
impl Stop {
    pub fn revoke(&self) {
        self.0.fetch_add(1, Ordering::SeqCst);
    }
    fn generation(&self) -> u64 {
        self.0.load(Ordering::SeqCst)
    }
}

pub struct Supervisor {
    stop: Stop,
    active: Option<u64>,
    allowed_window: u32,
    max_age: Duration,
    latest: Option<Arc<Capture>>,
    frame_id: u64,
}

impl Supervisor {
    pub fn new(allowed_window: u32, max_age: Duration) -> Self {
        Self {
            stop: Stop::default(),
            active: None,
            allowed_window,
            max_age,
            latest: None,
            frame_id: 0,
        }
    }

    pub fn stop_handle(&self) -> Stop {
        self.stop.clone()
    }

    pub fn resume_locally(&mut self) {
        self.latest = None;
        self.active = Some(self.stop.0.fetch_add(1, Ordering::SeqCst) + 1);
    }

    fn epoch(&self) -> Result<u64, Denied> {
        self.active
            .filter(|&e| e == self.stop.generation())
            .ok_or(Denied::Paused)
    }

    fn validate(&self, capture: &Capture) -> Result<(), Denied> {
        vision::validate_frame(capture)?;
        if capture.surface.window != self.allowed_window {
            return Err(Denied::WrongWindow);
        }
        if Instant::now()
            .checked_duration_since(capture.captured_at)
            .is_none_or(|age| age >= self.max_age)
        {
            return Err(Denied::Expired);
        }
        Ok(())
    }

    fn check(&mut self, input: Result<Capture, Denied>) -> Result<Capture, Denied> {
        let result = input.and_then(|c| {
            self.validate(&c)?;
            Ok(c)
        });
        if let Err(reason) = result
            && !matches!(reason, Denied::Protected | Denied::Expired)
        {
            self.stop.revoke();
        }
        result
    }

    pub fn observe(
        &mut self,
        capture: impl FnOnce() -> Result<Capture, Denied>,
    ) -> Result<Observation, Denied> {
        self.latest = None;
        let epoch = self.epoch()?;
        let frame = Arc::new(self.check(capture())?);
        self.epoch()?;
        self.frame_id += 1;
        self.latest = Some(frame.clone());
        Ok(Observation {
            stop: self.stop.clone(),
            frame,
            epoch,
            frame_id: self.frame_id,
        })
    }

    /// Recheck the view after inference. A failed check consumes this proposal.
    /// The last epoch read is the commit point. A submitted OS event cannot be recalled.
    pub fn commit(
        &mut self,
        action: Click,
        recapture: impl FnOnce() -> Result<Capture, Denied>,
        inject: impl FnOnce(Point) -> Result<(), Denied>,
    ) -> Result<(), Denied> {
        if action.epoch != self.epoch()? {
            return Err(Denied::Revoked);
        }
        if action.id != self.frame_id {
            return Err(Denied::StaleFrame);
        }
        let source = self.latest.as_ref().ok_or(Denied::AlreadyConsumed)?;
        if !Arc::ptr_eq(source, &action.frame) {
            return Err(Denied::StaleFrame);
        }
        self.latest.take();
        let s = action.frame.surface;
        if action.point.x >= s.width || action.point.y >= s.height {
            return Err(Denied::OutOfBounds);
        }
        let now = self.check(recapture())?;
        if now.surface != s {
            return Err(Denied::GeometryChanged);
        }
        if now.captured_at <= action.frame.captured_at {
            return Err(Denied::StaleFrame);
        }
        // Even a cropped proposal is bound to the entire visible frame.
        if !vision::same_pixels(&now, &action.frame) {
            return Err(Denied::PixelsChanged);
        }
        self.validate(&action.frame)?;
        self.epoch()?;
        inject(action.point).inspect_err(|_| self.stop.revoke())
    }
}

#[cfg(test)]
mod tests;
