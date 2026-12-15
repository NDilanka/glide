//! Contract proof using a deterministic two-window state machine. Both test
//! adapters read or write this in-memory app, without a native desktop backend.

use glide_core::Stop;
use glide_core::app_scope::{
    Backend, Bounds, Control, ControlId, ControlSnapshot, DesktopState, DispatchPermit,
    EffectObserver, EffectSnapshot, Error, MAX_CONTROLS, MAX_LABEL_BYTES, MAX_VALUE_BYTES, Mode,
    Observation, Operation, Outcome, Proposal, Role, Session, WindowIdentity,
};
use std::cell::RefCell;
use std::rc::Rc;
use std::time::Duration;

const TARGET: WindowIdentity = WindowIdentity {
    app: 17,
    process: 287,
    process_generation: 16,
    window: 53,
    window_generation: 6,
};
const FOREGROUND: WindowIdentity = WindowIdentity {
    app: 18,
    process: 288,
    window: 54,
    ..TARGET
};
const SEARCH: ControlId = ControlId(701);
const RESULT: ControlId = ControlId(909);
const OTHER_RESULT: ControlId = ControlId(991);
const TITLE: &str = "Quarterly summary";
const OTHER_TITLE: &str = "Quarterly schedule";
const QUERY: &str = "Quarterly";

#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct AppState {
    query: String,
    opened: Option<ControlId>,
    foreground_content: String,
}

struct World {
    window: WindowIdentity,
    desktop: DesktopState,
    app: AppState,
    controls: Vec<Control>,
    dispatched: usize,
}

impl Default for World {
    fn default() -> Self {
        Self {
            window: TARGET,
            desktop: DesktopState {
                foreground: Some(FOREGROUND),
                pointer: (-250, 91),
                focus_revision: 4,
                pointer_revision: 9,
            },
            app: AppState {
                foreground_content: "Unrelated window".into(),
                ..AppState::default()
            },
            controls: vec![
                control(SEARCH, Role::SearchField, Some("Search")),
                control(ControlId(702), Role::SearchField, None),
            ],
            dispatched: 0,
        }
    }
}

fn control(id: ControlId, role: Role, public_label: Option<&str>) -> Control {
    Control {
        id,
        role,
        public_label: public_label.map(str::to_owned),
        bounds: Bounds {
            x: 20,
            y: 60,
            width: 160,
            height: 26,
        },
        enabled: true,
    }
}

#[derive(Default)]
enum Fault {
    #[default]
    None,
    NoEffect,
    OtherResult,
    ChangeForegroundContent,
    ChangeFocus,
    MovePointer,
    RestorePointer,
}

struct Actions {
    world: Rc<RefCell<World>>,
    read_error: Option<Error>,
    fault: Fault,
    stop_at_dispatch: Option<Stop>,
    replace_at_dispatch: bool,
    focus_at_dispatch: bool,
}

impl Backend for Actions {
    fn read_controls(&mut self, _: WindowIdentity) -> Result<ControlSnapshot, Error> {
        if let Some(error) = self.read_error {
            return Err(error);
        }
        let world = self.world.borrow();
        Ok(ControlSnapshot {
            window: world.window,
            controls: world.controls.clone(),
        })
    }

    fn apply_if_current(
        &mut self,
        window: WindowIdentity,
        expected: &Control,
        operation: &Operation,
        permit: DispatchPermit<'_>,
    ) -> Result<(), Error> {
        let mut world = self.world.borrow_mut();
        if self.replace_at_dispatch {
            world.controls[0].id = ControlId(703);
        }
        if self.focus_at_dispatch {
            world.desktop.foreground = Some(TARGET);
            world.desktop.focus_revision += 1;
        }
        if world.window != window {
            return Err(Error::WrongWindow);
        }
        if world.desktop.foreground == Some(window) {
            return Err(Error::TargetForeground);
        }
        if !world.controls.contains(expected) {
            return Err(Error::StaleControl);
        }
        if let Some(stop) = &self.stop_at_dispatch {
            stop.revoke();
        }
        permit.dispatch(|| {
            world.dispatched += 1;
            if matches!(self.fault, Fault::NoEffect) {
                return Ok(());
            }
            match operation {
                Operation::SetValue(value) => {
                    world.app.query.clone_from(value);
                    world.controls.truncate(2);
                    if value == QUERY {
                        world.controls.extend([
                            control(OTHER_RESULT, Role::Result, Some(OTHER_TITLE)),
                            control(RESULT, Role::Result, Some(TITLE)),
                        ]);
                    }
                }
                Operation::Invoke => {
                    world.app.opened = Some(if matches!(self.fault, Fault::OtherResult) {
                        OTHER_RESULT
                    } else {
                        expected.id
                    });
                }
            }
            match self.fault {
                Fault::ChangeFocus => {
                    world.desktop.foreground = Some(TARGET);
                    world.desktop.focus_revision += 1;
                }
                Fault::MovePointer => {
                    world.desktop.pointer.0 += 1;
                    world.desktop.pointer_revision += 1;
                }
                Fault::RestorePointer => world.desktop.pointer_revision += 2,
                Fault::ChangeForegroundContent => world.app.foreground_content.clear(),
                _ => {}
            }
            Ok(())
        })
    }
}

struct Witness {
    world: Rc<RefCell<World>>,
    unavailable_after_dispatch: bool,
}

impl EffectObserver for Witness {
    type State = AppState;

    fn read_effect(&mut self, _: WindowIdentity) -> Result<EffectSnapshot<AppState>, Error> {
        let world = self.world.borrow();
        if self.unavailable_after_dispatch && world.dispatched > 0 {
            return Err(Error::BackendLost);
        }
        Ok(EffectSnapshot {
            window: world.window,
            desktop: world.desktop,
            app: world.app.clone(),
        })
    }

    fn confirms(
        &self,
        before: &AppState,
        after: &AppState,
        _: &Control,
        operation: &Operation,
    ) -> bool {
        if before.foreground_content != after.foreground_content {
            return false;
        }
        match operation {
            Operation::SetValue(value) => after.query == *value && before.opened == after.opened,
            Operation::Invoke => after.opened == Some(RESULT) && before.query == after.query,
        }
    }
}

struct Fixture {
    session: Session,
    actions: Actions,
    witness: Witness,
    world: Rc<RefCell<World>>,
}

impl Fixture {
    fn new() -> Self {
        let world = Rc::new(RefCell::new(World::default()));
        Self {
            session: Session::new(TARGET, Duration::from_secs(30)),
            actions: Actions {
                world: world.clone(),
                read_error: None,
                fault: Fault::None,
                stop_at_dispatch: None,
                replace_at_dispatch: false,
                focus_at_dispatch: false,
            },
            witness: Witness {
                world: world.clone(),
                unavailable_after_dispatch: false,
            },
            world,
        }
    }

    fn background() -> Self {
        let mut fix = Self::new();
        fix.session.authorize_locally(Mode::Background);
        fix
    }

    fn search(&mut self) -> Result<Observation, Error> {
        self.session
            .observe(Operation::SetValue(QUERY.into()), &mut self.actions)
    }

    fn commit(&mut self, proposal: Proposal) -> Result<Outcome, Error> {
        self.session
            .commit(proposal, &mut self.actions, &mut self.witness)
    }

    fn assert_unmodified(&self) {
        let world = self.world.borrow();
        assert_eq!(world.dispatched, 0);
        assert_eq!(world.app, World::default().app);
    }
}

fn select(observation: &Observation, label: &str) -> Proposal {
    let number = observation
        .controls()
        .iter()
        .find(|control| control.label == label)
        .unwrap()
        .number;
    observation.propose(number).unwrap()
}

#[test]
fn searches_and_opens_the_requested_result_in_the_background() {
    let mut fix = Fixture::background();
    let original_desktop = fix.world.borrow().desktop;
    let search = fix.search().unwrap();
    assert_eq!(search.controls().len(), 1, "protected label was exposed");
    assert_eq!(search.controls()[0].number, 1);
    assert!(search.propose(0).is_none());
    assert!(search.propose(2).is_none());
    assert_eq!(fix.commit(select(&search, "Search")), Ok(Outcome::Verified));

    let results = fix
        .session
        .observe(Operation::Invoke, &mut fix.actions)
        .unwrap();
    assert_eq!(results.controls().len(), 2);
    assert_eq!(results.controls()[0].label, OTHER_TITLE);
    assert_eq!(fix.commit(select(&results, TITLE)), Ok(Outcome::Verified));

    let world = fix.world.borrow();
    assert_eq!(world.window, TARGET);
    assert_eq!(world.desktop, original_desktop);
    assert_eq!(world.dispatched, 2);
    assert_eq!(world.app.query, QUERY);
    assert_eq!(world.app.opened, Some(RESULT));
    assert_eq!(world.app.foreground_content, "Unrelated window");
}

#[test]
fn requires_local_authorization_and_preview_cannot_commit_or_be_promoted() {
    let mut fix = Fixture::new();
    assert_eq!(fix.search().err(), Some(Error::Paused));
    fix.session.authorize_locally(Mode::default());

    let search = fix.search().unwrap();
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Ok(Outcome::Previewed)
    );
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::StaleObservation)
    );

    let search = fix.search().unwrap();
    fix.session.authorize_locally(Mode::Background);
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::StaleObservation)
    );
    fix.assert_unmodified();
}

#[test]
fn replacement_observations_and_sessions_cannot_reuse_a_numbered_proposal() {
    let mut fix = Fixture::background();
    let old = fix.search().unwrap();
    let fresh = fix.search().unwrap();
    assert_eq!(
        fix.commit(select(&old, "Search")),
        Err(Error::StaleObservation)
    );

    let mut other = Fixture::background();
    let _ = other.search().unwrap();
    assert_eq!(
        other.commit(select(&fresh, "Search")),
        Err(Error::StaleObservation)
    );
    other.assert_unmodified();

    assert_eq!(fix.commit(select(&fresh, "Search")), Ok(Outcome::Verified));
    assert_eq!(
        fix.commit(select(&fresh, "Search")),
        Err(Error::StaleObservation)
    );
    assert_eq!(fix.world.borrow().dispatched, 1);
}

#[test]
fn verifies_identity_role_label_bounds_and_enabled_state_again() {
    for change in [
        |control: &mut Control| control.id = ControlId(800),
        |control: &mut Control| control.role = Role::Button,
        |control: &mut Control| control.public_label = Some("Renamed".into()),
        |control: &mut Control| control.public_label = None,
        |control: &mut Control| control.bounds.x += 1,
    ] {
        let mut fix = Fixture::background();
        let search = fix.search().unwrap();
        change(&mut fix.world.borrow_mut().controls[0]);
        assert_eq!(
            fix.commit(select(&search, "Search")),
            Err(Error::StaleControl)
        );
        assert_eq!(
            fix.commit(select(&search, "Search")),
            Err(Error::StaleObservation)
        );
        fix.assert_unmodified();
    }

    let mut fix = Fixture::background();
    let search = fix.search().unwrap();
    fix.world.borrow_mut().controls[0].enabled = false;
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::ControlDisabled)
    );
    let disabled = fix.search().unwrap();
    assert!(!disabled.controls()[0].enabled);
    assert_eq!(
        fix.commit(select(&disabled, "Search")),
        Err(Error::ControlDisabled)
    );
    fix.assert_unmodified();
}

#[test]
fn prevents_races_at_dispatch_and_rejects_reused_app_process_or_window_ids() {
    for change in [
        |window: &mut WindowIdentity| window.app += 1,
        |window: &mut WindowIdentity| window.process += 1,
        |window: &mut WindowIdentity| window.process_generation += 1,
        |window: &mut WindowIdentity| window.window += 1,
        |window: &mut WindowIdentity| window.window_generation += 1,
    ] {
        let mut fix = Fixture::background();
        let search = fix.search().unwrap();
        change(&mut fix.world.borrow_mut().window);
        assert_eq!(
            fix.commit(select(&search, "Search")),
            Err(Error::WrongWindow)
        );
        assert_eq!(fix.search().err(), Some(Error::Revoked));
        fix.assert_unmodified();
    }

    let mut fix = Fixture::background();
    let search = fix.search().unwrap();
    fix.actions.replace_at_dispatch = true;
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::StaleControl)
    );
    fix.assert_unmodified();
}

#[test]
fn stop_at_dispatch_revokes_pending_work_until_fresh_local_authorization() {
    let mut fix = Fixture::background();
    let search = fix.search().unwrap();
    fix.actions.stop_at_dispatch = Some(fix.session.stop_handle());
    assert_eq!(fix.commit(select(&search, "Search")), Err(Error::Revoked));
    assert_eq!(fix.search().err(), Some(Error::Revoked));
    fix.assert_unmodified();

    fix.actions.stop_at_dispatch = None;
    fix.session.authorize_locally(Mode::Background);
    let fresh = fix.search().unwrap();
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::StaleObservation)
    );
    assert_eq!(fix.commit(select(&fresh, "Search")), Ok(Outcome::Verified));
}

#[test]
fn unobserved_foreground_revokes_the_session_before_dispatch() {
    let mut fix = Fixture::background();
    let search = fix.search().unwrap();
    fix.world.borrow_mut().desktop.foreground = None;
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::VerificationUnavailable)
    );
    fix.world.borrow_mut().desktop.foreground = Some(FOREGROUND);
    assert_eq!(fix.search().err(), Some(Error::Revoked));
    fix.assert_unmodified();
}

#[test]
fn unsupported_backend_permission_loss_and_foreground_target_have_no_effect() {
    for error in [
        Error::Unsupported,
        Error::PermissionLost,
        Error::BackendLost,
    ] {
        let mut fix = Fixture::background();
        let search = fix.search().unwrap();
        fix.actions.read_error = Some(error);
        assert_eq!(fix.commit(select(&search, "Search")), Err(error));
        fix.actions.read_error = None;
        assert_eq!(fix.search().err(), Some(Error::Revoked));
        fix.assert_unmodified();
    }

    let mut fix = Fixture::background();
    fix.world.borrow_mut().desktop.foreground = Some(TARGET);
    let search = fix.search().unwrap();
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::TargetForeground)
    );
    fix.assert_unmodified();

    let mut fix = Fixture::background();
    let search = fix.search().unwrap();
    fix.actions.focus_at_dispatch = true;
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::TargetForeground)
    );
    fix.assert_unmodified();
}

#[test]
fn rejects_oversized_ambiguous_or_nonprintable_control_metadata_and_values() {
    let mut fix = Fixture::background();
    let extra = control(RESULT, Role::Result, Some(TITLE));
    fix.world.borrow_mut().controls = vec![extra; MAX_CONTROLS + 1];
    assert_eq!(fix.search().err(), Some(Error::InvalidTable));
    fix.world.borrow_mut().controls.truncate(2);
    assert_eq!(fix.search().err(), Some(Error::InvalidTable));
    fix.world.borrow_mut().controls.truncate(1);

    for label in [
        "a".repeat(MAX_LABEL_BYTES + 1),
        "line\nbreak".into(),
        " ".into(),
    ] {
        fix.world.borrow_mut().controls[0].public_label = Some(label);
        assert_eq!(fix.search().err(), Some(Error::InvalidTable));
    }

    for value in ["a".repeat(MAX_VALUE_BYTES + 1), "line\nbreak".into()] {
        assert_eq!(
            fix.session
                .observe(Operation::SetValue(value), &mut fix.actions)
                .err(),
            Some(Error::InvalidValue)
        );
    }
    fix.assert_unmodified();
}

#[test]
fn independent_verification_detects_ineffective_or_nonisolated_dispatch() {
    for (fault, denied) in [
        (Fault::NoEffect, Error::EffectUnverified),
        (Fault::ChangeForegroundContent, Error::EffectUnverified),
        (Fault::ChangeFocus, Error::DesktopChanged),
        (Fault::MovePointer, Error::DesktopChanged),
        (Fault::RestorePointer, Error::DesktopChanged),
    ] {
        let mut fix = Fixture::background();
        fix.actions.fault = fault;
        let search = fix.search().unwrap();
        assert_eq!(fix.commit(select(&search, "Search")), Err(denied));
        assert_eq!(fix.world.borrow().dispatched, 1);
        assert_eq!(fix.search().err(), Some(Error::Revoked));
    }

    let mut fix = Fixture::background();
    let search = fix.search().unwrap();
    assert_eq!(fix.commit(select(&search, "Search")), Ok(Outcome::Verified));
    let result = fix
        .session
        .observe(Operation::Invoke, &mut fix.actions)
        .unwrap();
    fix.actions.fault = Fault::OtherResult;
    assert_eq!(
        fix.commit(select(&result, TITLE)),
        Err(Error::EffectUnverified)
    );
    assert_eq!(fix.world.borrow().app.opened, Some(OTHER_RESULT));
    assert_eq!(fix.search().err(), Some(Error::Revoked));
}

#[test]
fn lost_verification_revokes_authority_without_retrying_the_effect() {
    let mut fix = Fixture::background();
    fix.witness.unavailable_after_dispatch = true;
    let search = fix.search().unwrap();
    assert_eq!(
        fix.commit(select(&search, "Search")),
        Err(Error::VerificationUnavailable)
    );
    assert_eq!(fix.search().err(), Some(Error::Revoked));
    let world = fix.world.borrow();
    assert_eq!(world.dispatched, 1);
    assert_eq!(world.app.query, QUERY);
}
