//! External consumer tests using fixed replies. No fixture state or injector in the providers.
use glide_core::adapters::{GridJson, PixelText};
use glide_core::provider::{
    Capabilities, Failure, Locality, Mode, Outcome, Proposal, Provider, Request, Role, Session,
};
use glide_core::{Access, Capture, Denied, Point, Surface};
use std::sync::{Arc, mpsc::sync_channel};
use std::time::{Duration, Instant};

const TTL: Duration = Duration::from_secs(10);
const GOAL: &str = "Choose the highlighted row";
const TARGET: Point = Point { x: 3, y: 1 };

fn capture() -> Result<Capture, Denied> {
    let mut rgb = vec![0; 28];
    rgb[12..14].fill(255);
    rgb[26..28].fill(255);
    Ok(Capture {
        surface: Surface {
            window: 7,
            generation: 1,
            origin: (64, -82),
            width: 4,
            height: 2,
            stride: 14,
        },
        captured_at: Instant::now(),
        access: Access::Allowed,
        rgb,
    })
}

fn pixels(reply: &str) -> Arc<dyn Provider> {
    let reply = reply.to_owned();
    Arc::new(PixelText(move |_: &Request<'_>| Ok(reply.clone())))
}
fn grid(reply: &str) -> Arc<dyn Provider> {
    let reply = reply.to_owned();
    Arc::new(GridJson(move |_: &Request<'_>| Ok(reply.clone())))
}
fn recordings() -> [Arc<dyn Provider>; 2] {
    [
        pixels("CLICK 3 1"),
        grid(r#"{"op":"click","x":750,"y":500}"#),
    ]
}
fn active(mode: Mode, provider: Arc<dyn Provider>) -> Session {
    let mut s = Session::new(7, TTL, mode, provider).unwrap();
    s.resume_locally();
    s
}

#[test]
fn each_format_previews_or_executes_and_revalidates_the_view() {
    for provider in recordings() {
        for mode in [Mode::default(), Mode::Execute] {
            let mut s = active(mode, provider.clone());
            let mut calls = Vec::new();
            let action = s.begin(GOAL, capture).unwrap().run().unwrap().unwrap();
            let outcome = s
                .commit(action, capture, |p| {
                    calls.push(p);
                    Ok(())
                })
                .unwrap();
            match mode {
                Mode::Preview => {
                    assert_eq!(outcome, Outcome::Preview(TARGET));
                    assert!(calls.is_empty());
                }
                Mode::Execute => {
                    assert_eq!(outcome, Outcome::Executed(TARGET));
                    assert_eq!(calls, [TARGET]);
                }
            }
            let old = s.begin(GOAL, capture).unwrap().run().unwrap().unwrap();
            let changed = || {
                let mut frame = capture()?;
                frame.rgb[23] = 9;
                Ok(frame)
            };
            assert_eq!(
                s.commit(old, changed, |_| panic!()),
                Err(Failure::Policy(Denied::PixelsChanged))
            );
        }
    }
}

#[test]
fn adapter_sees_only_visible_rgb_and_the_requested_instruction() {
    let inspect = PixelText(|req: &Request<'_>| {
        assert_eq!(
            (req.frame_id, req.instruction, req.width, req.height),
            (1, GOAL, 4, 2)
        );
        assert_eq!(req.rgb, &[0; 24]);
        Ok("NOOP".into())
    });
    let mut s = active(Mode::Preview, Arc::new(inspect));
    let protected = || {
        Ok(Capture {
            access: Access::Protected,
            ..capture()?
        })
    };
    assert!(matches!(
        s.begin(GOAL, protected),
        Err(Failure::Policy(Denied::Protected))
    ));
    assert!(s.begin(GOAL, capture).unwrap().run().unwrap().is_none());
}

#[test]
fn invalid_answers_cannot_become_clicks() {
    for provider in [
        pixels("CLICK 4 0"),
        pixels("CLICK -1 0"),
        pixels("CLICK 1 1\nCLICK 2 1"),
        pixels(&" ".repeat(1025)),
        grid(r#"{"op":"click","x":1001,"y":0}"#),
        grid(r#"{"op":"click","x":1.5,"y":0}"#),
        grid(r#"{"op":"click","x":2,"y":1,"mode":"drive"}"#),
        grid(r#"{"op":"click","x":1,"x":2,"y":1}"#),
        grid(r#"{"op":"click"}"#),
        grid("[]"),
    ] {
        let mut s = active(Mode::Execute, provider);
        assert!(matches!(
            s.begin(GOAL, capture).unwrap().run(),
            Err(Failure::InvalidResponse)
        ));
    }
}

#[test]
fn normalized_far_edge_and_explicit_abstentions() {
    let mut s = active(Mode::Preview, grid(r#"{"op":"click","x":1000,"y":1000}"#));
    let edge = s.begin(GOAL, capture).unwrap().run().unwrap().unwrap();
    assert_eq!(
        s.commit(edge, capture, |_| panic!()),
        Ok(Outcome::Preview(TARGET))
    );
    for provider in [pixels("NOOP"), grid(r#"{"op":"abstain"}"#)] {
        s.switch(provider).unwrap();
        s.resume_locally();
        assert!(s.begin(GOAL, capture).unwrap().run().unwrap().is_none());
    }
}

struct Unsupported(Capabilities);
impl Provider for Unsupported {
    fn capabilities(&self) -> Capabilities {
        self.0
    }
    fn infer(&self, _: &Request<'_>) -> Result<Proposal, Failure> {
        panic!("must never dispatch")
    }
}

#[test]
fn unsupported_providers_are_rejected_before_capture_even_on_replacement() {
    let base = Capabilities::LOCAL_GROUNDING;
    for (caps, reason) in [
        (
            Capabilities {
                version: 99,
                ..base
            },
            Failure::IncompatibleVersion,
        ),
        (
            Capabilities {
                locality: Locality::Hosted,
                ..base
            },
            Failure::HostedDisabled,
        ),
        (
            Capabilities {
                roles: &[Role::Plan],
                ..base
            },
            Failure::UnsupportedRole,
        ),
    ] {
        let provider = Arc::new(Unsupported(caps));
        assert_eq!(
            Session::new(7, TTL, Mode::Preview, provider.clone()).err(),
            Some(reason)
        );
        let mut s = active(Mode::Execute, pixels("CLICK 3 1"));
        let job = s.begin(GOAL, capture).unwrap();
        assert_eq!(s.switch(provider), Err(reason));
        assert!(matches!(job.run(), Err(Failure::Cancelled)));
        assert!(matches!(
            s.begin(GOAL, || panic!()),
            Err(Failure::Policy(Denied::Paused))
        ));
    }
}

#[test]
fn replacing_a_blocked_provider_discards_its_late_answer_after_resume() {
    let (started, ready) = sync_channel(0);
    let (release, blocked) = sync_channel(0);
    let blocked = std::sync::Mutex::new(blocked);
    let slow = PixelText(move |req: &Request<'_>| {
        started.send(()).unwrap();
        blocked.lock().unwrap().recv().unwrap();
        assert!(req.cancelled());
        Ok("CLICK 0 0".into()) // Deliberately ignore cancellation.
    });
    let mut s = active(Mode::Execute, Arc::new(slow));
    let job = s.begin(GOAL, capture).unwrap();
    let worker = std::thread::spawn(move || job.run());
    ready.recv().unwrap();
    s.switch(grid(r#"{"op":"click","x":750,"y":500}"#)).unwrap();
    assert!(matches!(
        s.begin(GOAL, || panic!()),
        Err(Failure::Policy(Denied::Paused))
    ));
    s.resume_locally();
    let current = s.begin(GOAL, capture).unwrap().run().unwrap().unwrap();
    release.send(()).unwrap();
    assert!(matches!(worker.join().unwrap(), Err(Failure::Cancelled)));
    assert_eq!(
        s.commit(current, capture, |p| {
            assert_eq!(p, TARGET);
            Ok(())
        }),
        Ok(Outcome::Executed(TARGET))
    );
}

#[test]
fn switching_also_invalidates_completed_but_uncommitted_work() {
    let [a, b] = recordings();
    let mut s = active(Mode::Execute, a);
    let old = s.begin(GOAL, capture).unwrap().run().unwrap().unwrap();
    s.switch(b).unwrap();
    s.resume_locally();
    assert_eq!(
        s.commit(old, || panic!(), |_| panic!()),
        Err(Failure::Policy(Denied::Revoked))
    );
}

#[test]
fn superseded_stopped_or_orphaned_jobs_never_start() {
    let never =
        PixelText(|_: &Request<'_>| -> Result<String, Failure> { panic!("cancelled dispatch") });
    let mut s = active(Mode::Execute, Arc::new(never));
    let old = s.begin(GOAL, capture).unwrap();
    let next = s.begin(GOAL, capture).unwrap();
    assert!(matches!(old.run(), Err(Failure::Cancelled)));
    s.stop_handle().revoke();
    assert!(matches!(next.run(), Err(Failure::Cancelled)));
    s.resume_locally();
    let orphan = s.begin(GOAL, capture).unwrap();
    drop(s);
    assert!(matches!(orphan.run(), Err(Failure::Cancelled)));
}
