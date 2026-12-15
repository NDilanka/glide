use super::*;
use std::sync::mpsc::{Receiver, SyncSender, sync_channel};

const SURFACE: Surface = Surface {
    window: 7,
    generation: 1,
    origin: (0, 0),
    width: 2,
    height: 2,
    stride: 8,
};

struct FakeActor(Point);
impl Actor for FakeActor {
    fn locate(&self, _: Surface, _: &[u8]) -> Option<Point> {
        Some(self.0)
    }
}

fn frame() -> Capture {
    Capture {
        surface: SURFACE,
        access: Access::Allowed,
        captured_at: Instant::now(),
        rgb: vec![42; 16],
    }
}

fn active() -> Supervisor {
    let mut s = Supervisor::new(SURFACE.window, Duration::from_secs(5));
    s.resume_locally();
    s
}

fn propose(s: &mut Supervisor) -> Click {
    s.observe(|| Ok(frame()))
        .unwrap()
        .propose(&FakeActor(Point { x: 1, y: 1 }))
        .unwrap()
}

fn forbidden(_: Point) -> Result<(), Denied> {
    panic!("unexpected input")
}

#[test]
fn delayed_answer_cannot_cross_stop_and_resume() {
    let mut s = active();
    let stop = s.stop_handle();
    let obs = s.observe(|| Ok(frame())).unwrap();
    let (ready, wait_ready) = sync_channel(0);
    let (release, wait_release) = sync_channel(0);
    let (tx, rx) = sync_channel(1);
    struct DelayedActor {
        ready: SyncSender<()>,
        wait_release: Receiver<()>,
    }
    impl Actor for DelayedActor {
        fn locate(&self, _: Surface, _: &[u8]) -> Option<Point> {
            self.ready.send(()).unwrap();
            self.wait_release.recv().unwrap();
            Some(Point { x: 1, y: 1 })
        }
    }
    let actor = std::thread::spawn(move || {
        let pending = obs
            .propose(&DelayedActor {
                ready,
                wait_release,
            })
            .unwrap();
        tx.send(pending).unwrap();
    });
    wait_ready.recv().unwrap();
    stop.revoke();
    assert!(matches!(s.observe(|| Ok(frame())), Err(Denied::Paused)));
    s.resume_locally();
    let current = propose(&mut s);
    release.send(()).unwrap();
    actor.join().unwrap();
    assert_eq!(
        s.commit(rx.recv().unwrap(), || panic!(), forbidden),
        Err(Denied::Revoked)
    );
    s.commit(current, || Ok(frame()), |_| Ok(())).unwrap();
}

#[test]
fn takeover_during_recapture_wins() {
    let mut s = active();
    let pending = propose(&mut s);
    let stop = s.stop_handle();
    assert_eq!(
        s.commit(
            pending,
            || {
                stop.revoke();
                Ok(frame())
            },
            forbidden
        ),
        Err(Denied::Paused)
    );
}

#[test]
fn newest_observation_only_and_no_repeat() {
    let mut s = active();
    let old = propose(&mut s);
    let current = propose(&mut s);
    assert_eq!(
        s.commit(old, || panic!(), forbidden),
        Err(Denied::StaleFrame)
    );
    let mut hits = vec![];
    let mut fresh = frame();
    fresh.rgb[6] = 255; // padding, not a pixel
    s.commit(
        current.clone(),
        || Ok(fresh),
        |p| {
            hits.push(p);
            Ok(())
        },
    )
    .unwrap();
    assert_eq!(hits, [Point { x: 1, y: 1 }]);
    assert_eq!(
        s.commit(current, || panic!(), forbidden),
        Err(Denied::AlreadyConsumed)
    );
}

#[test]
fn separate_sessions_cannot_exchange_proposals() {
    let mut a = active();
    let mut b = active();
    let foreign = propose(&mut a);
    let local = propose(&mut b);
    assert_eq!(
        b.commit(foreign, || panic!(), forbidden),
        Err(Denied::StaleFrame)
    );
    b.commit(local, || Ok(frame()), |_| Ok(())).unwrap();
}

#[test]
fn protected_frame_never_reaches_actor_and_cancels_previous_work() {
    let mut s = active();
    let action = propose(&mut s);
    let mut marker = frame();
    marker.access = Access::Protected;
    marker.rgb.fill(255);
    assert!(matches!(s.observe(|| Ok(marker)), Err(Denied::Protected)));
    assert_eq!(
        s.commit(action, || panic!(), forbidden),
        Err(Denied::AlreadyConsumed)
    );
    let _clean = propose(&mut s);
}

#[test]
fn lost_authority_requires_new_local_resume() {
    for (access, reason) in [
        (Access::PermissionLost, Denied::PermissionLost),
        (Access::FocusLost, Denied::FocusLost),
    ] {
        let mut s = active();
        let a = propose(&mut s);
        assert_eq!(
            s.commit(a, || Ok(Capture { access, ..frame() }), forbidden),
            Err(reason)
        );
        assert!(matches!(s.observe(|| Ok(frame())), Err(Denied::Paused)));
        s.resume_locally();
        assert!(s.observe(|| Ok(frame())).is_ok());
    }
}

#[test]
fn stale_changed_or_unauthorized_views_are_denied() {
    type Mutation = fn(&mut Capture);
    let cases: &[(Denied, Mutation)] = &[
        (Denied::GeometryChanged, |c| c.surface.generation += 1),
        (Denied::GeometryChanged, |c| c.surface.origin.0 = -20),
        (Denied::WrongWindow, |c| c.surface.window += 1),
        (Denied::InvalidFrame, |c| c.surface.stride = 5),
        (Denied::InvalidFrame, |c| {
            c.rgb.pop();
        }),
        (Denied::Protected, |c| c.access = Access::Protected),
        (Denied::PixelsChanged, |c| c.rgb[11] = 0),
        (Denied::StaleFrame, |c| {
            c.captured_at -= Duration::from_secs(1)
        }),
        (Denied::Expired, |c| {
            c.captured_at -= Duration::from_secs(10)
        }),
    ];
    for &(reason, mutate) in cases {
        let mut s = active();
        let a = propose(&mut s);
        let mut next = frame();
        mutate(&mut next);
        assert_eq!(s.commit(a, || Ok(next), forbidden), Err(reason));
    }
}

#[test]
fn expired_original_or_invalid_point_never_executes() {
    let mut s = active();
    let a = propose(&mut s);
    s.max_age = Duration::ZERO;
    assert_eq!(s.commit(a, || Ok(frame()), forbidden), Err(Denied::Expired));
    let mut s = active();
    let outside = s
        .observe(|| Ok(frame()))
        .unwrap()
        .propose(&FakeActor(Point { x: 2, y: 0 }))
        .unwrap();
    assert_eq!(
        s.commit(outside, || panic!(), forbidden),
        Err(Denied::OutOfBounds)
    );
}

#[test]
fn disconnected_backend_pauses_control() {
    let mut s = active();
    let a = propose(&mut s);
    assert_eq!(
        s.commit(a, || Err(Denied::BackendLost), forbidden),
        Err(Denied::BackendLost)
    );
    assert!(matches!(s.observe(|| Ok(frame())), Err(Denied::Paused)));
    s.resume_locally();
    let b = propose(&mut s);
    assert_eq!(
        s.commit(b, || Ok(frame()), |_| Err(Denied::BackendLost)),
        Err(Denied::BackendLost)
    );
    assert!(matches!(s.observe(|| Ok(frame())), Err(Denied::Paused)));
}

#[test]
fn paused_runtime_neither_captures_nor_dispatches_queued_frames() {
    struct Unreachable;
    impl Actor for Unreachable {
        fn locate(&self, _: Surface, _: &[u8]) -> Option<Point> {
            panic!("actor ran while stopped")
        }
    }
    let mut s = Supervisor::new(7, Duration::from_secs(5));
    assert!(matches!(
        s.observe(|| panic!("capture before consent")),
        Err(Denied::Paused)
    ));
    s.resume_locally();
    let observation = s.observe(|| Ok(frame())).unwrap();
    s.stop_handle().revoke();
    assert!(observation.propose(&Unreachable).is_none());
    assert!(matches!(
        s.observe(|| panic!("capture after revoke")),
        Err(Denied::Paused)
    ));
    s.resume_locally();
    assert!(observation.propose(&Unreachable).is_none());
}
