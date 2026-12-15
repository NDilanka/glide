//! Local opt-in background actions on one application window.
//!
//! The model sees numbered controls. Local callers select the window, mode and
//! operation. Backend and observer implementations are trusted local code.

use crate::Stop;
use std::collections::HashSet;
use std::sync::{Arc, atomic::Ordering};
use std::time::{Duration, Instant};

pub const MAX_CONTROLS: usize = 64;
pub const MAX_LABEL_BYTES: usize = 96;
pub const MAX_VALUE_BYTES: usize = 512;

/// Locally established identities. Generations distinguish reused native IDs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WindowIdentity {
    pub app: u64,
    pub process: u32,
    pub process_generation: u64,
    pub window: u64,
    pub window_generation: u64,
}

/// Assigned by the backend and never reused within a window instance.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct ControlId(pub u64);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Bounds {
    pub x: i32,
    pub y: i32,
    pub width: u16,
    pub height: u16,
}

impl Bounds {
    fn is_valid(self) -> bool {
        self.width > 0
            && self.height > 0
            && self.x.checked_add(i32::from(self.width)).is_some()
            && self.y.checked_add(i32::from(self.height)).is_some()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    SearchField,
    Button,
    Result,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Mode {
    #[default]
    Preview,
    Background,
}

/// The trusted caller supplies any text. The model only selects a number.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Operation {
    SetValue(String),
    Invoke,
}

impl Operation {
    fn supports(&self, role: Role) -> bool {
        matches!(
            (self, role),
            (Self::SetValue(_), Role::SearchField) | (Self::Invoke, Role::Button | Role::Result)
        )
    }
}

/// Local-only control metadata. Use `None` for labels that cannot be shared.
/// Supply curated labels only, with no current field values or protected text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Control {
    pub id: ControlId,
    pub role: Role,
    pub public_label: Option<String>,
    pub bounds: Bounds,
    pub enabled: bool,
}

pub struct ControlSnapshot {
    /// The observed identity, resolved from the actual process and window.
    pub window: WindowIdentity,
    pub controls: Vec<Control>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    Paused,
    Revoked,
    Unsupported,
    PermissionLost,
    BackendLost,
    WrongWindow,
    InvalidTable,
    InvalidValue,
    StaleObservation,
    Expired,
    StaleControl,
    ControlDisabled,
    TargetForeground,
    DispatchUncertain,
    VerificationUnavailable,
    EffectUnverified,
    DesktopChanged,
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}

impl std::error::Error for Error {}

/// Application-scoped semantic operations only. Implementations must return
/// `Unsupported` when they cannot preserve focus and pointer or safely address
/// the same element instance. Global input is outside this contract.
pub trait Backend {
    fn read_controls(&mut self, window: WindowIdentity) -> Result<ControlSnapshot, Error>;

    /// Conditionally apply to the specified control in the specified window.
    /// Ensure the actual target is still in the background and matches all
    /// expected metadata at the point of application. Call `permit.dispatch`
    /// at that point. Return `DispatchUncertain` when an operation may have
    /// been submitted.
    fn apply_if_current(
        &mut self,
        window: WindowIdentity,
        expected: &Control,
        operation: &Operation,
        permit: DispatchPermit<'_>,
    ) -> Result<(), Error>;
}

/// The last successful check is the local commit point. Stop can revoke while
/// the backend checks the target, but cannot recall an operation it submitted.
pub struct DispatchPermit<'a> {
    stop: &'a Stop,
    epoch: u64,
    started_at: Instant,
    max_age: Duration,
    dispatched: &'a mut bool,
}

impl DispatchPermit<'_> {
    pub fn dispatch(self, apply: impl FnOnce() -> Result<(), Error>) -> Result<(), Error> {
        if self.started_at.elapsed() >= self.max_age {
            return Err(Error::Expired);
        }
        if self.stop.generation() != self.epoch {
            return Err(Error::Revoked);
        }
        *self.dispatched = true;
        apply()
    }
}

/// Revisions must cover all focus and pointer changes between samples,
/// including changes that return to the starting state.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DesktopState {
    pub foreground: Option<WindowIdentity>,
    pub pointer: (i32, i32),
    pub focus_revision: u64,
    pub pointer_revision: u64,
}

/// Foreground and pointer endpoints without an intervening event history.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DesktopSample {
    pub foreground: Option<WindowIdentity>,
    pub pointer: (i32, i32),
}

pub struct EffectSnapshot<State, Desktop = DesktopState> {
    pub window: WindowIdentity,
    pub desktop: Desktop,
    pub app: State,
}

/// Read application state and desktop isolation independently of the action
/// backend, without treating a dispatch acknowledgment as proof of effect.
pub trait EffectObserver<Desktop = DesktopState> {
    type State: PartialEq;

    fn read_effect(
        &mut self,
        window: WindowIdentity,
    ) -> Result<EffectSnapshot<Self::State, Desktop>, Error>;

    /// Check the expected application transition using independently read state.
    fn confirms(
        &self,
        before: &Self::State,
        after: &Self::State,
        control: &Control,
        operation: &Operation,
    ) -> bool;
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NumberedControl {
    pub number: u8,
    pub role: Role,
    pub label: String,
    pub enabled: bool,
}

/// Contains shareable control metadata and an observation-specific binding.
pub struct Observation {
    token: Arc<()>,
    controls: Vec<NumberedControl>,
}

impl Observation {
    pub fn controls(&self) -> &[NumberedControl] {
        &self.controls
    }

    pub fn propose(&self, number: u8) -> Option<Proposal> {
        if number == 0 || usize::from(number) > self.controls.len() {
            return None;
        }
        Some(Proposal {
            token: self.token.clone(),
            index: usize::from(number - 1),
        })
    }
}

pub struct Proposal {
    token: Arc<()>,
    index: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Previewed,
    Verified,
}

/// An independent application effect with equal desktop endpoint samples.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SampledOutcome {
    Previewed,
    EffectVerifiedWithDesktopSamples,
}

struct Source {
    token: Arc<()>,
    controls: Vec<Control>,
    operation: Operation,
    started_at: Instant,
}

/// A supervisor for one user-selected window. A new session starts paused.
pub struct Session {
    window: WindowIdentity,
    stop: Stop,
    active: Option<(u64, Mode)>,
    latest: Option<Source>,
    max_age: Duration,
}

impl Session {
    pub fn new(window: WindowIdentity, max_age: Duration) -> Self {
        Self {
            window,
            stop: Stop::default(),
            active: None,
            latest: None,
            max_age,
        }
    }

    pub fn stop_handle(&self) -> Stop {
        self.stop.clone()
    }

    /// Any mode change or resumption requires a fresh local authorization.
    pub fn authorize_locally(&mut self, mode: Mode) {
        self.latest = None;
        let epoch = self.stop.0.fetch_add(1, Ordering::SeqCst) + 1;
        self.active = Some((epoch, mode));
    }

    pub fn observe(
        &mut self,
        operation: Operation,
        backend: &mut impl Backend,
    ) -> Result<Observation, Error> {
        self.latest = None;
        let (epoch, _) = self.authorization()?;
        if let Operation::SetValue(value) = &operation
            && (value.len() > MAX_VALUE_BYTES || value.chars().any(char::is_control))
        {
            return Err(Error::InvalidValue);
        }
        let started_at = Instant::now();
        let controls: Vec<_> = self
            .read_controls(backend)?
            .into_iter()
            .filter(|control| control.public_label.is_some() && operation.supports(control.role))
            .collect();
        self.check_pending(epoch, started_at)?;
        let token = Arc::new(());
        let numbered = controls
            .iter()
            .enumerate()
            .map(|(index, control)| NumberedControl {
                number: (index + 1) as u8,
                role: control.role,
                label: control.public_label.clone().expect("only public controls"),
                enabled: control.enabled,
            })
            .collect();
        self.latest = Some(Source {
            token: token.clone(),
            controls,
            operation,
            started_at,
        });
        Ok(Observation {
            token,
            controls: numbered,
        })
    }

    /// A matching attempt consumes the permit, including every denial and
    /// preview. Take a new observation before retrying or changing mode.
    pub fn commit(
        &mut self,
        proposal: Proposal,
        backend: &mut impl Backend,
        observer: &mut impl EffectObserver,
    ) -> Result<Outcome, Error> {
        self.commit_with(proposal, backend, observer, |desktop| desktop.foreground)
    }

    /// For explicitly qualified providers that can sample the foreground and
    /// pointer but cannot attest to changes that return between samples.
    pub fn commit_sampled(
        &mut self,
        proposal: Proposal,
        backend: &mut impl Backend,
        observer: &mut impl EffectObserver<DesktopSample>,
    ) -> Result<SampledOutcome, Error> {
        self.commit_with(proposal, backend, observer, |desktop| desktop.foreground)
            .map(|outcome| match outcome {
                Outcome::Previewed => SampledOutcome::Previewed,
                Outcome::Verified => SampledOutcome::EffectVerifiedWithDesktopSamples,
            })
    }

    fn commit_with<D: PartialEq>(
        &mut self,
        proposal: Proposal,
        backend: &mut impl Backend,
        observer: &mut impl EffectObserver<D>,
        foreground: impl FnOnce(&D) -> Option<WindowIdentity>,
    ) -> Result<Outcome, Error> {
        let (epoch, mode) = self.authorization()?;
        let source = self.latest.as_ref().ok_or(Error::StaleObservation)?;
        if !Arc::ptr_eq(&source.token, &proposal.token) {
            return Err(Error::StaleObservation);
        }
        let source = self.latest.take().expect("matching source");
        self.check_pending(epoch, source.started_at)?;
        let expected = &source.controls[proposal.index];
        if !expected.enabled {
            return Err(Error::ControlDisabled);
        }
        if mode == Mode::Preview {
            self.revalidate(backend, expected)?;
            self.check_pending(epoch, source.started_at)?;
            return Ok(Outcome::Previewed);
        }

        let before = self.read_effect(observer)?;
        let foreground = foreground(&before.desktop);
        if foreground.is_none() {
            return Err(self.fail_closed(Error::VerificationUnavailable));
        }
        if foreground == Some(self.window) {
            return Err(Error::TargetForeground);
        }
        self.check_pending(epoch, source.started_at)?;
        self.revalidate(backend, expected)?;
        self.check_pending(epoch, source.started_at)?;
        let mut dispatched = false;
        let result = backend.apply_if_current(
            self.window,
            expected,
            &source.operation,
            DispatchPermit {
                stop: &self.stop,
                epoch,
                started_at: source.started_at,
                max_age: self.max_age,
                dispatched: &mut dispatched,
            },
        );
        if !dispatched {
            return Err(self.fail_closed(result.err().unwrap_or(Error::BackendLost)));
        }

        let verified = self.verify(observer, before, expected, &source.operation);
        if verified.is_err() {
            self.stop.revoke();
        }
        verified?;
        if result.is_err() {
            self.stop.revoke();
            return Err(Error::DispatchUncertain);
        }
        Ok(Outcome::Verified)
    }

    fn authorization(&self) -> Result<(u64, Mode), Error> {
        let (epoch, mode) = self.active.ok_or(Error::Paused)?;
        if self.stop.generation() != epoch {
            return Err(Error::Revoked);
        }
        Ok((epoch, mode))
    }

    fn check_pending(&self, epoch: u64, started_at: Instant) -> Result<(), Error> {
        if self.stop.generation() != epoch {
            return Err(Error::Revoked);
        }
        if started_at.elapsed() >= self.max_age {
            return Err(Error::Expired);
        }
        Ok(())
    }

    fn read_controls(&self, backend: &mut impl Backend) -> Result<Vec<Control>, Error> {
        let snapshot = backend
            .read_controls(self.window)
            .map_err(|error| self.fail_closed(error))?;
        if snapshot.window != self.window {
            return Err(self.fail_closed(Error::WrongWindow));
        }
        if snapshot.controls.len() > MAX_CONTROLS {
            return Err(Error::InvalidTable);
        }
        let mut ids = HashSet::with_capacity(snapshot.controls.len());
        for control in &snapshot.controls {
            if !ids.insert(control.id)
                || !control.bounds.is_valid()
                || control.public_label.as_ref().is_some_and(|label| {
                    label.trim().is_empty()
                        || label.len() > MAX_LABEL_BYTES
                        || label.chars().any(char::is_control)
                })
            {
                return Err(Error::InvalidTable);
            }
        }
        Ok(snapshot.controls)
    }

    fn revalidate(&self, backend: &mut impl Backend, expected: &Control) -> Result<(), Error> {
        let controls = self.read_controls(backend)?;
        let current = controls
            .iter()
            .find(|control| control.id == expected.id)
            .ok_or(Error::StaleControl)?;
        if !current.enabled {
            return Err(Error::ControlDisabled);
        }
        if current != expected {
            return Err(Error::StaleControl);
        }
        Ok(())
    }

    fn read_effect<D, O: EffectObserver<D>>(
        &self,
        observer: &mut O,
    ) -> Result<EffectSnapshot<O::State, D>, Error> {
        let sample = observer
            .read_effect(self.window)
            .map_err(|error| self.fail_closed(error))?;
        if sample.window != self.window {
            return Err(self.fail_closed(Error::WrongWindow));
        }
        Ok(sample)
    }

    fn verify<D: PartialEq, O: EffectObserver<D>>(
        &self,
        observer: &mut O,
        before: EffectSnapshot<O::State, D>,
        control: &Control,
        operation: &Operation,
    ) -> Result<(), Error> {
        let after = self
            .read_effect(observer)
            .map_err(|_| Error::VerificationUnavailable)?;
        if after.desktop != before.desktop {
            return Err(Error::DesktopChanged);
        }
        if before.app == after.app
            || !observer.confirms(&before.app, &after.app, control, operation)
        {
            return Err(Error::EffectUnverified);
        }
        Ok(())
    }

    fn fail_closed(&self, error: Error) -> Error {
        if matches!(
            error,
            Error::Unsupported
                | Error::PermissionLost
                | Error::WrongWindow
                | Error::BackendLost
                | Error::DispatchUncertain
                | Error::VerificationUnavailable
        ) {
            self.stop.revoke();
        }
        error
    }
}
