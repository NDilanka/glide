//! Qualification controller. Only the local PowerShell host owns a UIA session.
use glide_core::Stop;
use glide_core::app_scope::*;
use serde::Deserialize;
use serde::de::DeserializeOwned;
use serde_json::json;
use std::ffi::OsString;
use std::io::{self, BufRead, Read, Write};
use std::path::PathBuf;
use std::time::Duration;

fn request<T: DeserializeOwned>(command: &str) -> Result<T, Error> {
    let mut out = io::stdout().lock();
    writeln!(out, "{command}")
        .and_then(|()| out.flush())
        .map_err(|_| Error::BackendLost)?;
    let mut line = String::new();
    io::stdin()
        .lock()
        .take(8193)
        .read_line(&mut line)
        .map_err(|_| Error::BackendLost)?;
    if line.len() > 8192 || !line.ends_with('\n') {
        return Err(Error::BackendLost);
    }
    serde_json::from_str(&line).map_err(|_| Error::BackendLost)
}

// The host binds the sole fixture to one checked root runtime ID for the
// lifetime of this channel. A root or process replacement terminates it.
#[derive(Deserialize)]
struct Identity(u32, u64, u64);

impl From<Identity> for WindowIdentity {
    fn from(id: Identity) -> Self {
        Self {
            app: 1,
            process: id.0,
            process_generation: id.1,
            window: id.2,
            window_generation: 1,
        }
    }
}

#[derive(Deserialize)]
struct Row {
    id: u64,
    name: String,
    enabled: bool,
    x: i32,
    y: i32,
    width: u16,
    height: u16,
}

#[derive(Deserialize)]
struct Table {
    identity: Identity,
    rows: Vec<Row>,
}

#[derive(Default)]
struct Actions {
    submitted: usize,
    stop_at_dispatch: Option<Stop>,
}

impl Backend for Actions {
    fn read_controls(&mut self, _: WindowIdentity) -> Result<ControlSnapshot, Error> {
        let table: Table = request("snapshot")?;
        let controls = table
            .rows
            .into_iter()
            .map(|row| Control {
                id: ControlId(row.id),
                role: Role::Button,
                public_label: Some(row.name),
                enabled: row.enabled,
                bounds: Bounds {
                    x: row.x,
                    y: row.y,
                    width: row.width,
                    height: row.height,
                },
            })
            .collect();
        Ok(ControlSnapshot {
            window: table.identity.into(),
            controls,
        })
    }

    fn apply_if_current(
        &mut self,
        window: WindowIdentity,
        expected: &Control,
        operation: &Operation,
        permit: DispatchPermit<'_>,
    ) -> Result<(), Error> {
        let current = self.read_controls(window)?;
        if current.window != window {
            return Err(Error::WrongWindow);
        }
        if !current.controls.contains(expected) {
            return Err(Error::StaleControl);
        }
        if *operation != Operation::Invoke {
            return Err(Error::Unsupported);
        }
        if let Some(stop) = self.stop_at_dispatch.take() {
            stop.revoke();
        }
        permit.dispatch(|| {
            self.submitted += 1;
            let applied: bool = request(&format!("invoke {}", expected.id.0))?;
            applied.then_some(()).ok_or(Error::DispatchUncertain)
        })
    }
}

#[derive(Deserialize)]
struct Sample {
    identity: Identity,
    foreground: u64,
    pointer: (i32, i32),
}

struct Witness(PathBuf);

impl Witness {
    fn state(&self) -> Result<(String, String), Error> {
        let state = std::fs::read_to_string(&self.0).map_err(|_| Error::VerificationUnavailable)?;
        let mut lines = state.trim_start_matches('\u{feff}').lines();
        match (lines.next(), lines.next(), lines.next()) {
            (Some(selected), Some(receipt), None) => Ok((selected.to_owned(), receipt.to_owned())),
            _ => Err(Error::VerificationUnavailable),
        }
    }
}

impl EffectObserver<DesktopSample> for Witness {
    type State = (String, String);

    fn read_effect(
        &mut self,
        _: WindowIdentity,
    ) -> Result<EffectSnapshot<Self::State, DesktopSample>, Error> {
        let sample: Sample = request("desktop")?;
        let window = WindowIdentity::from(sample.identity);
        let foreground = match sample.foreground {
            0 => None,
            handle if handle == window.window => Some(window),
            // Only compare the opaque foreground handle across samples.
            handle => Some(WindowIdentity {
                app: 0,
                window: handle,
                process: 0,
                process_generation: 0,
                window_generation: 0,
            }),
        };
        Ok(EffectSnapshot {
            app: self.state()?,
            window,
            desktop: DesktopSample {
                foreground,
                pointer: sample.pointer,
            },
        })
    }

    fn confirms(
        &self,
        before: &Self::State,
        after: &Self::State,
        control: &Control,
        _: &Operation,
    ) -> bool {
        match control.public_label.as_deref() {
            Some("Confirm item") => {
                before.0 == after.0 && before.1 == "None" && after.1 == format!("{}:1", before.0)
            }
            Some("Choose Quartz") => after.0 == "Quartz" && before.1 == after.1,
            Some("Choose Cobalt") => after.0 == "Cobalt" && before.1 == after.1,
            _ => false,
        }
    }
}

fn observe(
    session: &mut Session,
    actions: &mut Actions,
    name: &str,
) -> Result<(Proposal, Proposal), Error> {
    let observation = session.observe(Operation::Invoke, actions)?;
    let number = observation
        .controls()
        .iter()
        .find(|row| row.label == name)
        .ok_or(Error::StaleControl)?
        .number;
    Ok((
        observation.propose(number).ok_or(Error::InvalidTable)?,
        observation.propose(number).ok_or(Error::InvalidTable)?,
    ))
}

fn background(window: WindowIdentity) -> Session {
    let mut session = Session::new(window, Duration::from_secs(20));
    session.authorize_locally(Mode::Background);
    session
}

fn run(state_path: OsString, item: &str) -> Result<(), Box<dyn std::error::Error>> {
    let alternate = match item {
        "Quartz" => "Cobalt",
        "Cobalt" => "Quartz",
        _ => return Err("unknown fixture item".into()),
    };
    let window: WindowIdentity = request::<Identity>("identity")?.into();
    let mut session = background(window);
    let mut actions = Actions::default();
    let mut witness = Witness(state_path.into());
    let initial = witness.state()?;
    if initial != ("None".into(), "None".into()) {
        return Err("fixture already used".into());
    }

    let mut wrong = background(WindowIdentity {
        process_generation: window.process_generation ^ 1,
        ..window
    });
    if observe(&mut wrong, &mut actions, "Choose Quartz").err() != Some(Error::WrongWindow)
        || witness.state()? != initial
        || actions.submitted != 0
    {
        return Err("wrong identity check failed".into());
    }

    let verified = SampledOutcome::EffectVerifiedWithDesktopSamples;
    let (choice, _) = observe(&mut session, &mut actions, &format!("Choose {alternate}"))?;
    if session.commit_sampled(choice, &mut actions, &mut witness)? != verified {
        return Err("alternate selection missing".into());
    }
    let (stale, _) = observe(&mut session, &mut actions, "Confirm item")?;
    // A second authorized session changes the real WPF button while the first
    // session holds its old runtime identity.
    let mut replacement = background(window);
    let (choice, _) = observe(&mut replacement, &mut actions, &format!("Choose {item}"))?;
    if replacement.commit_sampled(choice, &mut actions, &mut witness)? != verified {
        return Err("requested selection missing".into());
    }

    let pending = (item.to_owned(), "None".to_owned());
    if session.commit_sampled(stale, &mut actions, &mut witness) != Err(Error::StaleControl)
        || actions.submitted != 2
        || witness.state()? != pending
    {
        return Err("stale control check failed".into());
    }

    let (stopped, _) = observe(&mut session, &mut actions, "Confirm item")?;
    actions.stop_at_dispatch = Some(session.stop_handle());
    if session.commit_sampled(stopped, &mut actions, &mut witness) != Err(Error::Revoked)
        || actions.submitted != 2
        || witness.state()? != pending
    {
        return Err("stop at dispatch check failed".into());
    }
    session.authorize_locally(Mode::Background);
    let (confirm, replay) = observe(&mut session, &mut actions, "Confirm item")?;
    if session.commit_sampled(confirm, &mut actions, &mut witness)? != verified {
        return Err("confirmation missing".into());
    }

    let receipt = format!("{item}:1");
    if session.commit_sampled(replay, &mut actions, &mut witness) != Err(Error::StaleObservation)
        || actions.submitted != 3
        || witness.state()? != (item.to_owned(), receipt.clone())
    {
        return Err("replay check failed".into());
    }
    let report = json!({"receipt":receipt,"submitted":actions.submitted,
        "rejections":["WrongWindow","StaleControl","Revoked","StaleObservation"]});
    println!("result {report}");
    Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args_os().skip(1);
    let path = args.next().ok_or("fixture state path required")?;
    let item = args
        .next()
        .and_then(|s| s.into_string().ok())
        .ok_or("fixture item required")?;
    if args.next().is_some() {
        return Err("unexpected arguments".into());
    }
    run(path, &item)
}
