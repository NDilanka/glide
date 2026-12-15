use super::*;
use crate::x11::test_press;
use crate::{demo, models, x11::Fixture};
use glide_core::provider::{Capabilities, Failure, Mode, Proposal, Provider, Request, Session};
use glide_core::{Denied, Point};
use std::time::Instant;
use x11rb::CURRENT_TIME;
use x11rb::protocol::xproto::{ImageFormat, InputFocus};

const WAIT: Duration = Duration::from_secs(3);
const TTL: Duration = Duration::from_secs(60);

struct SlowProvider {
    started: mpsc::Sender<()>,
    observed_stop: mpsc::Sender<()>,
}

impl Provider for SlowProvider {
    fn capabilities(&self) -> Capabilities {
        Capabilities::LOCAL_GROUNDING
    }
    fn infer(&self, request: &Request<'_>) -> Result<Proposal, Failure> {
        let deadline = Instant::now() + WAIT;
        self.started.send(()).map_err(|_| Failure::Unavailable)?;
        while !request.cancelled() {
            if Instant::now() >= deadline {
                return Err(Failure::Unavailable);
            }
            thread::sleep(Duration::from_millis(1));
        }
        self.observed_stop
            .send(())
            .map_err(|_| Failure::Unavailable)?;
        // A late, otherwise valid proposal must still be discarded.
        Ok(Proposal::Click(Point { x: 20, y: 20 }))
    }
}

#[test]
fn native_stop_and_target_takeover_cancel_running_provider() -> Result<()> {
    for press_target in [false, true] {
        let (started, ready) = mpsc::channel();
        let (observed_stop, stopped) = mpsc::channel();
        let mut session = Session::new(
            demo::SURFACE.window,
            TTL,
            Mode::Preview,
            Arc::new(SlowProvider {
                started,
                observed_stop,
            }),
        )?;
        session.resume_locally();
        let fixture = Fixture::for_session(Mode::Preview, session.stop_handle())?;
        let bar = fixture.controls.as_ref().unwrap().window;
        fixture.draw(0, 0)?;
        let job = session.begin("locate button", || demo::capture(&fixture))?;
        let worker = thread::spawn(move || job.run());
        ready.recv_timeout(WAIT)?;
        test_press(&fixture, if press_target { fixture.window } else { bar })?;
        stopped.recv_timeout(WAIT)?;
        assert!(matches!(worker.join().unwrap(), Err(Failure::Cancelled)));
        assert!(matches!(
            session.begin("retry", || demo::capture(&fixture)),
            Err(Failure::Policy(Denied::Paused))
        ));
        session.resume_locally();
        assert!(fixture.capture().is_err(), "a stopped fixture reopened");
        assert!(fixture.click(20, 20).is_err());
        let expected = if press_target { vec![(24, 12)] } else { vec![] };
        assert_eq!(fixture.presses()?, expected);
    }
    Ok(())
}

#[test]
fn stop_is_visible_outside_observation_and_gates_ready_proposals() -> Result<()> {
    for interrupt in ["stop", "focus-out", "remove-control"] {
        let mut session = Session::new(
            demo::SURFACE.window,
            TTL,
            Mode::Preview,
            models::providers()[0].1.clone(),
        )?;
        session.resume_locally();
        let fixture = Fixture::for_session(Mode::Preview, session.stop_handle())?;
        let bar = fixture.controls.as_ref().unwrap().window;
        fixture.draw(0, 0)?;
        let rgb = fixture.capture()?;
        assert_eq!(rgb.len(), 640 * 480 * 3);
        for (i, pixel) in rgb.as_chunks::<3>().0.iter().enumerate() {
            let expected = if i / 640 < 40 && i % 640 < 40 {
                [0, 0, 255]
            } else {
                [0; 3]
            };
            assert_eq!(*pixel, expected);
        }
        let paint = || -> Result<Vec<u8>> {
            Ok(fixture
                .conn
                .get_image(
                    ImageFormat::Z_PIXMAP,
                    bar,
                    0,
                    0,
                    WIDTH,
                    BAR_HEIGHT,
                    u32::MAX,
                )?
                .reply()?
                .data)
        };
        let painted = paint()?;
        let colors = painted
            .chunks_exact(fixture.bytes_per_pixel)
            .collect::<std::collections::HashSet<_>>();
        assert_eq!(
            colors.len(),
            2,
            "Stop label and background must both be visible"
        );
        fixture.conn.clear_area(false, bar, 0, 0, 0, 0)?.check()?;
        assert_eq!(painted, paint()?, "Stop must survive expose and repaint");
        let proposal = session
            .begin("locate", || demo::capture(&fixture))?
            .run()?
            .unwrap();
        match interrupt {
            "stop" => test_press(&fixture, bar)?,
            "focus-out" => fixture
                .conn
                .set_input_focus(InputFocus::NONE, bar, CURRENT_TIME)?
                .check()?,
            _ => fixture.conn.unmap_window(bar)?.check()?,
        }
        assert!(matches!(
            session.commit(
                proposal,
                || demo::capture(&fixture),
                |_| panic!("preview attempted delivery")
            ),
            Err(Failure::Policy(Denied::Paused | Denied::BackendLost))
        ));
        assert!(fixture.presses()?.is_empty());
    }
    Ok(())
}
