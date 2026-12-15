//! Version 1 of the trusted, in-process grounding interface.
//! A provider gets an approved image and a read-only cancellation signal.
use crate::vision::{Rect, pack};
use crate::{Capture, Click, Denied, Observation, Point, Stop, Supervisor};
use std::sync::{Arc, Weak};
use std::time::Duration;

pub const API_VERSION: u16 = 1;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    GroundRgb,
    Plan,
    Transcribe,
    Live,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Locality {
    Local,
    Hosted,
}

#[derive(Clone, Copy, Debug)]
pub struct Capabilities {
    pub version: u16,
    pub locality: Locality,
    pub roles: &'static [Role],
}

impl Capabilities {
    pub const LOCAL_GROUNDING: Self = Self {
        version: API_VERSION,
        locality: Locality::Local,
        roles: &[Role::GroundRgb],
    };

    fn check(self) -> Result<(), Failure> {
        if self.version != API_VERSION {
            return Err(Failure::IncompatibleVersion);
        }
        if self.locality != Locality::Local {
            return Err(Failure::HostedDisabled);
        }
        if !self.roles.contains(&Role::GroundRgb) {
            return Err(Failure::UnsupportedRole);
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Failure {
    IncompatibleVersion,
    UnsupportedRole,
    HostedDisabled,
    Cancelled,
    InvalidResponse,
    Unavailable,
    Policy(Denied),
}

impl From<Denied> for Failure {
    fn from(reason: Denied) -> Self {
        Self::Policy(reason)
    }
}
impl std::fmt::Display for Failure {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}
impl std::error::Error for Failure {}

pub struct Request<'a> {
    pub instruction: &'a str,
    pub frame_id: u64,
    pub width: u16,
    pub height: u16,
    /// Coordinates in a proposal are relative to this image, including for crops.
    pub region: Rect,
    pub surface_size: (u16, u16),
    /// Contiguous RGB8 pixels. Native padding and window handles stay local.
    pub rgb: &'a [u8],
    job: &'a Job,
}
impl Request<'_> {
    pub fn cancelled(&self) -> bool {
        self.job.cancelled()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Proposal {
    Click(Point),
    Abstain,
}

pub trait Provider: Send + Sync {
    fn capabilities(&self) -> Capabilities;
    fn infer(&self, input: &Request<'_>) -> Result<Proposal, Failure>;
}

#[derive(Default, Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    #[default]
    Preview,
    Execute,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Preview(Point),
    Executed(Point),
}

/// Opaque and single-use. Only the originating session can commit the result.
pub struct Pending(Click);

/// Owns everything needed for inference off the control thread.
pub struct Job {
    provider: Arc<dyn Provider>,
    observation: Observation,
    instruction: String,
    current: Weak<()>,
    max_age: Duration,
}

impl Job {
    fn cancelled(&self) -> bool {
        self.current.strong_count() == 0
            || self.observation.stop.generation() != self.observation.epoch
            || self.observation.frame.captured_at.elapsed() >= self.max_age
    }

    pub fn run(self) -> Result<Option<Pending>, Failure> {
        let region = Rect::full(self.observation.frame.surface);
        self.run_region(region)
    }

    pub(crate) fn source(&self) -> Arc<Capture> {
        self.observation.frame.clone()
    }

    pub(crate) fn run_region(self, region: Rect) -> Result<Option<Pending>, Failure> {
        if self.cancelled() {
            return Err(Failure::Cancelled);
        }
        let frame = &self.observation.frame;
        let s = frame.surface;
        let packed;
        let rgb = if region == Rect::full(s) && s.stride == usize::from(s.width) * 3 {
            &frame.rgb
        } else {
            packed = pack(frame, region)?;
            &packed
        };
        let input = Request {
            instruction: &self.instruction,
            frame_id: self.observation.frame_id(),
            width: region.width,
            height: region.height,
            region,
            surface_size: (s.width, s.height),
            rgb,
            job: &self,
        };
        if input.cancelled() {
            return Err(Failure::Cancelled);
        }
        let reply = self.provider.infer(&input);
        if input.cancelled() {
            return Err(Failure::Cancelled);
        }
        match reply? {
            Proposal::Abstain => Ok(None),
            Proposal::Click(p) => {
                let point = region.to_surface(p).ok_or(Failure::InvalidResponse)?;
                Ok(Some(Pending(self.observation.bind(point))))
            }
        }
    }
}

/// One session = one authorized surface, one delivery mode and one active adapter.
/// A new observation cancels prior work. Upstream capture must coalesce raw frames.
pub struct Session {
    supervisor: Supervisor,
    mode: Mode,
    provider: Arc<dyn Provider>,
    // The only strong reference. Replacing/dropping it cancels a queued or active job.
    current: Option<Arc<()>>,
}

impl Session {
    pub fn new(
        window: u32,
        max_age: Duration,
        mode: Mode,
        provider: Arc<dyn Provider>,
    ) -> Result<Self, Failure> {
        provider.capabilities().check()?;
        Ok(Self {
            supervisor: Supervisor::new(window, max_age),
            mode,
            provider,
            current: None,
        })
    }

    pub fn stop_handle(&self) -> Stop {
        self.supervisor.stop_handle()
    }
    pub fn resume_locally(&mut self) {
        self.supervisor.resume_locally();
    }

    /// Even a failed replacement pauses the old adapter. Nothing resumes implicitly.
    pub fn switch(&mut self, next: Arc<dyn Provider>) -> Result<(), Failure> {
        self.stop_handle().revoke();
        self.current = None;
        next.capabilities().check()?;
        self.provider = next;
        Ok(())
    }

    // Sampling does not grant a permit or displace a running job. The stream
    // decides whether the new pixels actually invalidate the previous view.
    pub(crate) fn sample(
        &mut self,
        capture: impl FnOnce() -> Result<Capture, Denied>,
    ) -> Result<Capture, Failure> {
        self.supervisor.epoch()?;
        let frame = self.supervisor.check(capture())?;
        self.supervisor.epoch()?;
        Ok(frame)
    }

    pub(crate) fn invalidate(&mut self) {
        self.current = None;
        self.supervisor.latest = None;
    }

    pub(crate) fn active(&self) -> bool {
        self.supervisor.epoch().is_ok()
    }

    pub fn begin(
        &mut self,
        instruction: &str,
        capture: impl FnOnce() -> Result<Capture, Denied>,
    ) -> Result<Job, Failure> {
        self.current = None;
        let observation = self.supervisor.observe(capture)?;
        let current = Arc::downgrade(self.current.insert(Arc::new(())));
        Ok(Job {
            observation,
            provider: self.provider.clone(),
            instruction: instruction.to_owned(),
            current,
            max_age: self.supervisor.max_age,
        })
    }

    pub fn commit(
        &mut self,
        pending: Pending,
        recapture: impl FnOnce() -> Result<Capture, Denied>,
        inject: impl FnOnce(Point) -> Result<(), Denied>,
    ) -> Result<Outcome, Failure> {
        let point = pending.0.point;
        match self.mode {
            Mode::Preview => {
                self.supervisor.commit(pending.0, recapture, |_| Ok(()))?;
                Ok(Outcome::Preview(point))
            }
            Mode::Execute => {
                self.supervisor.commit(pending.0, recapture, inject)?;
                Ok(Outcome::Executed(point))
            }
        }
    }
}
