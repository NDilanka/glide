//! External tests for the continuous capture and local commit contract.
use glide_core::provider::{
    Capabilities, Failure, Mode, Outcome, Proposal, Provider, Request, Session,
};
use glide_core::stream::{Completion, Strategy, Stream, Work};
use glide_core::vision::Rect;
use glide_core::{Access, Capture, Denied, Point, Surface};
use std::sync::{Arc, mpsc};
use std::thread;
use std::time::{Duration, Instant};

const TTL: Duration = Duration::from_secs(60);
const WAIT: Duration = Duration::from_secs(10);
const WINDOW: u32 = 7;
const INSTRUCTION: &str = "Save the requested download";
const TARGET: Point = Point { x: 4, y: 2 };
const MARK: Point = Point { x: 5, y: 3 };
const FULL: Rect = Rect {
    x: 0,
    y: 0,
    width: 8,
    height: 5,
};

fn frame(marker: u16) -> Capture {
    let surface = Surface {
        window: WINDOW,
        generation: 1,
        origin: (64, -82),
        width: FULL.width,
        height: FULL.height,
        stride: usize::from(FULL.width) * 3 + 3,
    };
    let mut capture = Capture {
        surface,
        access: Access::Allowed,
        captured_at: Instant::now(),
        rgb: vec![0; surface.stride * usize::from(surface.height)],
    };
    let offset = usize::from(TARGET.y) * surface.stride + usize::from(TARGET.x) * 3;
    capture.rgb[offset..offset + 3].copy_from_slice(&[12, 34, 56]);
    let offset = usize::from(MARK.y) * surface.stride + usize::from(MARK.x) * 3;
    capture.rgb[offset..offset + 2].copy_from_slice(&marker.to_le_bytes());
    capture
}

struct Invocation {
    frame_id: u64,
    instruction: String,
    width: u16,
    height: u16,
    rgb: Vec<u8>,
    reply: mpsc::SyncSender<(Proposal, Option<bool>)>,
}

impl Invocation {
    fn answer(self, proposal: Proposal) {
        self.reply.try_send((proposal, None)).unwrap();
    }

    fn answer_cancelled(self) {
        self.reply
            .try_send((Proposal::Click(TARGET), Some(true)))
            .unwrap();
    }
}

struct BlockingProvider(mpsc::Sender<Invocation>);

impl Provider for BlockingProvider {
    fn capabilities(&self) -> Capabilities {
        Capabilities::LOCAL_GROUNDING
    }

    fn infer(&self, request: &Request<'_>) -> Result<Proposal, Failure> {
        let (reply, receive) = mpsc::sync_channel(1);
        self.0
            .send(Invocation {
                frame_id: request.frame_id,
                instruction: request.instruction.to_owned(),
                width: request.width,
                height: request.height,
                rgb: request.rgb.to_vec(),
                reply,
            })
            .expect("test controller dropped");
        let (proposal, cancelled) = receive
            .recv_timeout(WAIT)
            .expect("test did not release worker");
        if let Some(cancelled) = cancelled {
            assert_eq!(request.cancelled(), cancelled);
        }
        Ok(proposal)
    }
}

fn blocked_provider() -> (Arc<dyn Provider>, mpsc::Receiver<Invocation>) {
    let (send, receive) = mpsc::channel();
    (Arc::new(BlockingProvider(send)), receive)
}

fn active(mode: Mode, strategy: Strategy, provider: Arc<dyn Provider>) -> Stream {
    let session = Session::new(WINDOW, TTL, mode, provider).unwrap();
    let mut stream = Stream::new(session, INSTRUCTION, strategy);
    stream.resume_locally();
    stream
}

fn start(
    work: Work,
    calls: &mpsc::Receiver<Invocation>,
) -> (thread::JoinHandle<Completion>, Invocation) {
    let worker = thread::spawn(move || work.run());
    let call = calls.recv_timeout(WAIT).unwrap();
    (worker, call)
}

#[test]
fn duplicate_pixels_and_row_padding_coalesce_while_inference_runs() {
    let (provider, calls) = blocked_provider();
    let mut stream = active(Mode::Preview, Strategy::Full, provider);
    assert!(stream.sample(|| Ok(frame(0))).unwrap());
    let work = stream.dispatch().unwrap().unwrap();
    let (worker, call) = start(work, &calls);
    assert_eq!(call.instruction, INSTRUCTION);
    assert_eq!((call.width, call.height), (FULL.width, FULL.height));
    assert_eq!(call.rgb.len(), usize::from(FULL.width * FULL.height) * 3);

    for padding in [64, 128, 255] {
        let mut duplicate = frame(0);
        for row in duplicate.rgb.chunks_exact_mut(duplicate.surface.stride) {
            row[usize::from(FULL.width) * 3..].fill(padding);
        }
        assert!(!stream.sample(|| Ok(duplicate)).unwrap());
        assert!(!stream.queued());
        assert!(stream.dispatch().unwrap().is_none());
    }
    call.answer(Proposal::Click(TARGET));
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || Ok(frame(0)),
            |_| panic!("preview injected")
        ),
        Ok(Some(Outcome::Preview(TARGET)))
    );
    assert!(stream.dispatch().unwrap().is_none());
    let stats = stream.stats();
    assert_eq!(
        (stats.sampled, stats.coalesced, stats.dispatched),
        (4, 3, 1)
    );
}

#[test]
fn a_burst_while_inference_is_blocked_keeps_only_the_newest_waiting_frame() {
    let (provider, calls) = blocked_provider();
    let mut stream = active(Mode::Execute, Strategy::Full, provider);
    assert!(stream.sample(|| Ok(frame(0))).unwrap());
    let work = stream.dispatch().unwrap().unwrap();
    let (worker, first) = start(work, &calls);
    let first_id = first.frame_id;

    for marker in 1..=1000 {
        assert!(stream.sample(|| Ok(frame(marker))).unwrap());
        assert!(stream.queued());
        assert!(stream.dispatch().unwrap().is_none());
    }
    first.answer(Proposal::Click(Point { x: 0, y: 0 }));
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || panic!("stale result recaptured"),
            |_| panic!("stale result injected")
        ),
        Err(Failure::Cancelled)
    );

    let work = stream.dispatch().unwrap().unwrap();
    assert!(!stream.queued());
    let (worker, last) = start(work, &calls);
    assert!(last.frame_id > first_id);
    assert_eq!(last.instruction, INSTRUCTION);
    let offset = usize::from(MARK.y * last.width + MARK.x) * 3;
    assert_eq!(&last.rgb[offset..offset + 2], &1000_u16.to_le_bytes());
    last.answer(Proposal::Click(TARGET));
    let mut effects = Vec::new();
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || Ok(frame(1000)),
            |point| {
                effects.push(point);
                Ok(())
            }
        ),
        Ok(Some(Outcome::Executed(TARGET)))
    );
    assert_eq!(effects, [TARGET]);
    assert!(stream.dispatch().unwrap().is_none());
    let stats = stream.stats();
    assert_eq!(
        (stats.sampled, stats.replaced, stats.dispatched),
        (1001, 999, 2)
    );
}

#[test]
fn returning_to_identical_pixels_does_not_restore_an_old_permit() {
    let (provider, calls) = blocked_provider();
    let mut stream = active(Mode::Execute, Strategy::Full, provider);
    stream.sample(|| Ok(frame(0))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    let (worker, old) = start(work, &calls);
    let old_id = old.frame_id;
    old.answer(Proposal::Click(TARGET));
    let old = worker.join().unwrap();

    assert!(stream.sample(|| Ok(frame(1))).unwrap());
    assert!(stream.sample(|| Ok(frame(0))).unwrap());
    assert_eq!(
        stream.finish(
            old,
            || panic!("stale result recaptured"),
            |_| panic!("stale result injected")
        ),
        Err(Failure::Cancelled)
    );
    let work = stream.dispatch().unwrap().unwrap();
    let (worker, new) = start(work, &calls);
    assert!(new.frame_id > old_id);
    new.answer(Proposal::Click(TARGET));
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || Ok(frame(0)),
            |point| {
                assert_eq!(point, TARGET);
                Ok(())
            }
        ),
        Ok(Some(Outcome::Executed(TARGET)))
    );
}

#[test]
fn blocked_access_clears_pending_pixels_and_cancels_the_worker() {
    for (access, denial) in [
        (Access::Protected, Denied::Protected),
        (Access::FocusLost, Denied::FocusLost),
        (Access::PermissionLost, Denied::PermissionLost),
    ] {
        let (provider, calls) = blocked_provider();
        let mut stream = active(
            Mode::Preview,
            Strategy::Changes {
                context: Rect {
                    x: TARGET.x,
                    y: TARGET.y,
                    width: 1,
                    height: 1,
                },
                padding: 0,
            },
            provider,
        );
        stream.sample(|| Ok(frame(0))).unwrap();
        let work = stream.dispatch().unwrap().unwrap();
        let (worker, old) = start(work, &calls);
        assert!(stream.sample(|| Ok(frame(1))).unwrap());
        assert!(stream.queued());

        assert_eq!(
            stream.sample(|| Ok(Capture {
                access,
                ..frame(0xffff)
            })),
            Err(Failure::Policy(denial))
        );
        assert!(!stream.queued());
        old.answer_cancelled();
        assert_eq!(
            stream.finish(
                worker.join().unwrap(),
                || panic!("blocked result recaptured"),
                |_| panic!("blocked result injected")
            ),
            Err(Failure::Cancelled)
        );
        if access != Access::Protected {
            assert_eq!(
                stream.sample(|| panic!("captured after loss of authority")),
                Err(Failure::Policy(Denied::Paused))
            );
            stream.resume_locally();
        }
        assert!(stream.sample(|| Ok(frame(1))).unwrap());
        let work = stream.dispatch().unwrap().unwrap();
        assert_eq!(work.region(), FULL);
        let (worker, fresh) = start(work, &calls);
        let offset = usize::from(MARK.y * fresh.width + MARK.x) * 3;
        assert_eq!(&fresh.rgb[offset..offset + 2], &1_u16.to_le_bytes());
        fresh.answer(Proposal::Abstain);
        assert_eq!(
            stream.finish(
                worker.join().unwrap(),
                || panic!("abstention recaptured"),
                |_| panic!("abstention injected")
            ),
            Ok(None)
        );
    }
}

#[test]
fn replacing_a_blocked_provider_requires_local_resume_and_rejects_the_late_answer() {
    let (old_provider, old_calls) = blocked_provider();
    let (new_provider, new_calls) = blocked_provider();
    let mut stream = active(Mode::Execute, Strategy::Full, old_provider);
    stream.sample(|| Ok(frame(0))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    let (old_worker, old) = start(work, &old_calls);
    stream.sample(|| Ok(frame(1))).unwrap();

    stream.switch(new_provider).unwrap();
    assert!(!stream.queued());
    assert_eq!(
        stream.sample(|| panic!("captured before local resume")),
        Err(Failure::Policy(Denied::Paused))
    );
    stream.resume_locally();
    assert!(stream.dispatch().unwrap().is_none());
    stream.sample(|| Ok(frame(1))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    let (new_worker, new) = start(work, &new_calls);
    old.answer_cancelled();
    assert_eq!(
        stream.finish(
            old_worker.join().unwrap(),
            || panic!("old provider recaptured"),
            |_| panic!("old provider injected")
        ),
        Err(Failure::Cancelled)
    );
    assert_eq!(new.instruction, INSTRUCTION);
    new.answer(Proposal::Click(TARGET));
    assert_eq!(
        stream.finish(
            new_worker.join().unwrap(),
            || Ok(frame(1)),
            |point| {
                assert_eq!(point, TARGET);
                Ok(())
            }
        ),
        Ok(Some(Outcome::Executed(TARGET)))
    );
}

#[test]
fn dropping_the_stream_cancels_blocked_inference() {
    let (provider, calls) = blocked_provider();
    let mut stream = active(Mode::Preview, Strategy::Full, provider);
    stream.sample(|| Ok(frame(0))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    let (worker, call) = start(work, &calls);
    drop(stream);
    call.answer_cancelled();
    drop(worker.join().unwrap());
}

#[test]
fn crops_keep_instruction_and_coordinates_and_refresh_after_geometry_changes() {
    let (provider, calls) = blocked_provider();
    let mut stream = active(
        Mode::Execute,
        Strategy::Changes {
            context: Rect {
                x: 3,
                y: 1,
                width: 2,
                height: 2,
            },
            padding: 0,
        },
        provider,
    );
    let moved = |marker| {
        let mut fresh = frame(marker);
        fresh.surface.generation += 1;
        fresh.surface.origin.0 -= 25;
        fresh
    };

    stream.sample(|| Ok(frame(0))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    assert_eq!(work.region(), FULL);
    let (worker, full) = start(work, &calls);
    assert_eq!(full.instruction, INSTRUCTION);
    full.answer(Proposal::Abstain);
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || panic!("abstention recaptured"),
            |_| panic!("abstention injected")
        ),
        Ok(None)
    );

    stream.sample(|| Ok(frame(1))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    assert_eq!(
        work.region(),
        Rect {
            x: 3,
            y: 1,
            width: 3,
            height: 3
        }
    );
    let (worker, crop) = start(work, &calls);
    assert_eq!(crop.instruction, INSTRUCTION);
    assert_eq!((crop.width, crop.height), (3, 3));
    let mut expected = [0; 27];
    expected[12..15].copy_from_slice(&[12, 34, 56]);
    expected[24] = 1;
    assert_eq!(crop.rgb, expected);
    crop.answer(Proposal::Click(Point { x: 1, y: 1 }));
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || Ok(frame(1)),
            |point| {
                assert_eq!(point, TARGET);
                Ok(())
            }
        ),
        Ok(Some(Outcome::Executed(TARGET)))
    );

    // The same visible pixels in a moved surface require a new full view.
    assert!(stream.sample(|| Ok(moved(1))).unwrap());
    let work = stream.dispatch().unwrap().unwrap();
    assert_eq!(work.region(), FULL);
    let (worker, full) = start(work, &calls);
    assert_eq!((full.width, full.height), (FULL.width, FULL.height));
    assert_eq!(full.instruction, INSTRUCTION);
    full.answer(Proposal::Abstain);
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || panic!("abstention recaptured"),
            |_| panic!("abstention injected")
        ),
        Ok(None)
    );

    stream.sample(|| Ok(moved(2))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    assert_ne!(work.region(), FULL);
    let (worker, crop) = start(work, &calls);
    crop.answer(Proposal::Click(Point { x: 1, y: 1 }));
    assert_eq!(
        stream.finish(
            worker.join().unwrap(),
            || {
                let mut fresh = moved(2);
                fresh.rgb[0] = 1;
                Ok(fresh)
            },
            |_| panic!("change outside the crop was ignored")
        ),
        Err(Failure::Policy(Denied::PixelsChanged))
    );

    let stats = stream.stats();
    assert_eq!((stats.full, stats.cropped), (2, 2));
}

#[test]
fn stop_during_final_recapture_prevents_injection() {
    let (provider, calls) = blocked_provider();
    let mut stream = active(Mode::Execute, Strategy::Full, provider);
    stream.sample(|| Ok(frame(0))).unwrap();
    let work = stream.dispatch().unwrap().unwrap();
    let (worker, call) = start(work, &calls);
    call.answer(Proposal::Click(TARGET));
    let proposal = worker.join().unwrap();

    let stop = stream.stop_handle();
    let (recapturing, started) = mpsc::sync_channel(1);
    let (revoked, done) = mpsc::sync_channel(1);
    let revoker = thread::spawn(move || {
        started.recv_timeout(WAIT).unwrap();
        stop.revoke();
        revoked.try_send(()).unwrap();
    });
    assert_eq!(
        stream.finish(
            proposal,
            || {
                recapturing.try_send(()).unwrap();
                done.recv_timeout(WAIT).unwrap();
                Ok(frame(0))
            },
            |_| panic!("injected after Stop")
        ),
        Err(Failure::Policy(Denied::Paused))
    );
    revoker.join().unwrap();
    assert_eq!(
        stream.sample(|| panic!("captured after Stop")),
        Err(Failure::Policy(Denied::Paused))
    );
}

#[test]
fn a_shared_provider_preserves_each_streams_instruction_and_permit() {
    let (provider, calls) = blocked_provider();
    let mut first = active(Mode::Execute, Strategy::Full, provider.clone());
    let other_instruction = "Open the completed download";
    let mut second = Stream::new(
        Session::new(WINDOW, TTL, Mode::Execute, provider).unwrap(),
        other_instruction,
        Strategy::Full,
    );
    second.resume_locally();
    first.sample(|| Ok(frame(0))).unwrap();
    let (first_worker, first_call) = start(first.dispatch().unwrap().unwrap(), &calls);
    second.sample(|| Ok(frame(0))).unwrap();
    let (second_worker, second_call) = start(second.dispatch().unwrap().unwrap(), &calls);
    assert_eq!(first_call.instruction, INSTRUCTION);
    assert_eq!(second_call.instruction, other_instruction);
    assert_eq!(first_call.rgb, second_call.rgb);

    first_call.answer(Proposal::Click(Point { x: 0, y: 0 }));
    assert_eq!(
        second.finish(
            first_worker.join().unwrap(),
            || panic!("foreign permit recaptured"),
            |_| panic!("foreign permit injected")
        ),
        Err(Failure::Cancelled)
    );
    second_call.answer(Proposal::Click(TARGET));
    assert_eq!(
        second.finish(
            second_worker.join().unwrap(),
            || Ok(frame(0)),
            |point| {
                assert_eq!(point, TARGET);
                Ok(())
            }
        ),
        Ok(Some(Outcome::Executed(TARGET)))
    );
}
