//! Drives the disposable Tk app through local pipes. See background/README.md.
use glide_core::app_scope::Role;
use glide_core::app_scope::{
    Backend, Bounds, Control, ControlId, ControlSnapshot, DesktopState, DispatchPermit,
    EffectObserver, EffectSnapshot, Error, Mode, Observation, Operation, Outcome, Session,
    WindowIdentity,
};
use serde_json::{Value, json};
use std::io::{self, BufRead, Write};
use std::time::Duration;

const QUERY: &str = "Quarterly";
const RESULT: &str = "Quarterly summary";

fn exchange(request: Value) -> Result<Value, Error> {
    let mut stdout = io::stdout().lock();
    writeln!(stdout, "{request}")
        .and_then(|()| stdout.flush())
        .map_err(|_| Error::BackendLost)?;
    let mut line = String::new();
    let count = io::stdin()
        .lock()
        .read_line(&mut line)
        .map_err(|_| Error::BackendLost)?;
    if count == 0 {
        return Err(Error::BackendLost);
    }
    let reply: Value = serde_json::from_str(&line).map_err(|_| Error::BackendLost)?;
    match reply["error"].as_str() {
        None => Ok(reply),
        Some("unsupported") => Err(Error::Unsupported),
        Some("target_foreground") => Err(Error::TargetForeground),
        Some("stale") => Err(Error::StaleControl),
        Some(_) => Err(Error::BackendLost),
    }
}

fn decode<T: serde::de::DeserializeOwned>(value: &Value) -> Result<T, Error> {
    serde_json::from_value(value.clone()).map_err(|_| Error::BackendLost)
}

fn identity(value: &Value) -> Result<WindowIdentity, Error> {
    let (app, process, process_generation, window, window_generation) = decode(value)?;
    Ok(WindowIdentity {
        app,
        process,
        process_generation,
        window,
        window_generation,
    })
}

fn encode_id(window: WindowIdentity) -> Value {
    json!([
        window.app,
        window.process,
        window.process_generation,
        window.window,
        window.window_generation
    ])
}

fn read_control(value: &Value) -> Result<Control, Error> {
    let [x, y, width, height]: [i32; 4] = decode(&value["bounds"])?;
    let role = match value["role"].as_str() {
        Some("search") => Role::SearchField,
        Some("result") => Role::Result,
        _ => return Err(Error::BackendLost),
    };
    Ok(Control {
        id: ControlId(decode(&value["id"])?),
        role,
        public_label: decode(&value["label"])?,
        bounds: Bounds {
            x,
            y,
            width: u16::try_from(width).map_err(|_| Error::BackendLost)?,
            height: u16::try_from(height).map_err(|_| Error::BackendLost)?,
        },
        enabled: decode(&value["enabled"])?,
    })
}

struct Actions;

impl Backend for Actions {
    fn read_controls(&mut self, _: WindowIdentity) -> Result<ControlSnapshot, Error> {
        let reply = exchange(json!({"method":"controls"}))?;
        let controls = reply["controls"].as_array().ok_or(Error::BackendLost)?;
        Ok(ControlSnapshot {
            window: identity(&reply["window"])?,
            controls: controls
                .iter()
                .map(read_control)
                .collect::<Result<Vec<_>, _>>()?,
        })
    }

    fn apply_if_current(
        &mut self,
        window: WindowIdentity,
        expected: &Control,
        operation: &Operation,
        permit: DispatchPermit<'_>,
    ) -> Result<(), Error> {
        let operation = match operation {
            Operation::SetValue(value) => json!({"name":"set_value", "value":value}),
            Operation::Invoke => json!({"name":"invoke"}),
        };
        let Bounds {
            x,
            y,
            width,
            height,
        } = expected.bounds;
        // The app handles the guarded comparison and semantic operation together
        // on its UI thread. The Rust process has no X11 or widget handle.
        permit.dispatch(|| {
            exchange(json!({
                "method":"apply",
                "window":encode_id(window),
                "control":{
                    "id":expected.id.0,
                    "role":if expected.role == Role::SearchField {"search"} else {"result"},
                    "label":expected.public_label,
                    "bounds":[x,y,width,height],
                    "enabled":expected.enabled,
                },
                "operation":operation
            }))
            .map(|_| ())
        })
    }
}

struct Witness;

impl EffectObserver for Witness {
    type State = Value;

    fn read_effect(&mut self, _: WindowIdentity) -> Result<EffectSnapshot<Value>, Error> {
        let reply = exchange(json!({"method":"witness"}))?;
        Ok(EffectSnapshot {
            window: identity(&reply["window"])?,
            desktop: DesktopState {
                foreground: Some(identity(&reply["foreground"])?),
                pointer: decode(&reply["pointer"])?,
                focus_revision: decode(&reply["focus_revision"])?,
                pointer_revision: decode(&reply["pointer_revision"])?,
            },
            app: reply.get("app").ok_or(Error::BackendLost)?.clone(),
        })
    }

    fn confirms(&self, before: &Value, after: &Value, _: &Control, operation: &Operation) -> bool {
        if before["foreground_content"] != after["foreground_content"] {
            return false;
        }
        match operation {
            Operation::SetValue(query) => {
                after["query"].as_str() == Some(query)
                    && after["visible_results"] == json!(["Quarterly schedule", RESULT])
                    && after["opened"] == before["opened"]
            }
            Operation::Invoke => after["opened"] == RESULT && before["query"] == after["query"],
        }
    }
}

fn select(observation: &Observation, label: &str) -> glide_core::app_scope::Proposal {
    let number = observation
        .controls()
        .iter()
        .find(|row| row.label == label)
        .unwrap()
        .number;
    observation.propose(number).unwrap()
}

fn main() -> Result<(), Error> {
    let initial = exchange(json!({"method":"witness"}))?;
    let mut session = Session::new(identity(&initial["window"])?, Duration::from_secs(5));
    let (mut actions, mut witness) = (Actions, Witness);
    let set_query = || Operation::SetValue(QUERY.into());
    let proof = |session: &mut Session, actions: &mut Actions, witness: &mut Witness| {
        let observation = session.observe(set_query(), actions)?;
        session.commit(select(&observation, "Search"), actions, witness)
    };

    session.authorize_locally(Mode::Preview);
    assert_eq!(
        proof(&mut session, &mut actions, &mut witness),
        Ok(Outcome::Previewed)
    );

    session.authorize_locally(Mode::Background);
    let stale = session.observe(set_query(), &mut actions)?;
    exchange(json!({"method":"replace_search_control"}))?;
    assert_eq!(
        session.commit(select(&stale, "Search"), &mut actions, &mut witness),
        Err(Error::StaleControl)
    );

    let unsupported = session.observe(set_query(), &mut actions)?;
    exchange(json!({"method":"set_backend_enabled", "enabled":false}))?;
    assert_eq!(
        session.commit(select(&unsupported, "Search"), &mut actions, &mut witness),
        Err(Error::Unsupported)
    );
    exchange(json!({"method":"set_backend_enabled", "enabled":true}))?;
    assert_eq!(
        session.observe(set_query(), &mut actions).err(),
        Some(Error::Revoked)
    );

    session.authorize_locally(Mode::Background);
    let stopped = session.observe(set_query(), &mut actions)?;
    session.stop_handle().revoke();
    assert_eq!(
        session.commit(select(&stopped, "Search"), &mut actions, &mut witness),
        Err(Error::Revoked)
    );
    let after_denials = exchange(json!({"method":"witness"}))?;
    assert_eq!(after_denials["actions"], 0);
    assert_eq!(after_denials["app"], initial["app"]);

    session.authorize_locally(Mode::Background);
    assert_eq!(
        proof(&mut session, &mut actions, &mut witness),
        Ok(Outcome::Verified)
    );
    let results = session.observe(Operation::Invoke, &mut actions)?;
    assert_eq!(
        session.commit(select(&results, RESULT), &mut actions, &mut witness),
        Ok(Outcome::Verified)
    );

    let final_state = exchange(json!({"method":"witness"}))?;
    assert_eq!(final_state["actions"], 2);
    assert_eq!(final_state["app"]["opened"], RESULT);
    for key in [
        "foreground",
        "pointer",
        "focus_revision",
        "pointer_revision",
    ] {
        assert_eq!(initial[key], final_state[key], "{key}");
    }
    println!(
        "{}",
        json!({
            "method":"done",
            "preview":"Previewed",
            "replacement":"StaleControl",
            "unavailable_backend":"Unsupported",
            "stop":"Revoked",
            "search":"Verified",
            "open_result":"Verified",
            "initial":initial,
            "after_denials":after_denials,
            "final":final_state
        })
    );
    Ok(())
}
