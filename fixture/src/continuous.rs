//! Synchronize the first response with a real, independent X11 capture burst.
use super::{
    demo::{SURFACE, capture},
    models,
    x11::Fixture,
};
use anyhow::{Context, Result, ensure};
use glide_core::provider::{
    Capabilities, Failure, Mode, Outcome, Proposal, Provider, Request, Session,
};
use glide_core::stream::{Strategy, Stream};
use glide_core::vision::Rect;
use glide_core::{Denied, Point};
use std::sync::{Arc, Mutex, mpsc};
use std::thread;
use std::time::Duration;

const WAIT: Duration = Duration::from_secs(10);

struct Delayed {
    inner: Arc<dyn Provider>,
    first: Mutex<Option<(mpsc::Sender<()>, mpsc::Receiver<()>)>>,
}

impl Provider for Delayed {
    fn capabilities(&self) -> Capabilities {
        self.inner.capabilities()
    }

    fn infer(&self, request: &Request<'_>) -> Result<Proposal, Failure> {
        let reply = self.inner.infer(request)?;
        let gate = self.first.lock().map_err(|_| Failure::Unavailable)?.take();
        if let Some((ready, release)) = gate {
            ready.send(()).map_err(|_| Failure::Unavailable)?;
            release
                .recv_timeout(WAIT)
                .map_err(|_| Failure::Unavailable)?;
            // Simulate a provider that returns the obsolete proposal anyway.
        }
        Ok(reply)
    }
}

pub(super) fn run(mode: Mode) -> Result<()> {
    for (name, inner) in models::providers() {
        let (ready, started) = mpsc::channel();
        let (release, latch) = mpsc::channel();
        let provider = Arc::new(Delayed {
            inner,
            first: Mutex::new(Some((ready, latch))),
        });
        let session = Session::new(SURFACE.window, WAIT, mode, provider)?;
        let fixture = Fixture::for_session(mode, session.stop_handle())?;
        let observe = || capture(&fixture);
        let inject = |p: Point| fixture.click(p.x, p.y).map_err(|_| Denied::BackendLost);
        let strategy = Strategy::Changes {
            context: Rect {
                x: 80,
                y: 60,
                width: 120,
                height: 20,
            },
            padding: 4,
        };
        let mut stream = Stream::new(session, "Locate the blue button", strategy);
        stream.resume_locally();
        fixture.draw(160, 100)?;
        ensure!(stream.sample(observe)?);
        let initial = stream.dispatch()?.context("missing initial frame")?;
        ensure!(initial.region() == Rect::full(SURFACE));
        let worker = thread::spawn(move || initial.run());
        started.recv_timeout(WAIT)?;
        ensure!(!stream.sample(observe)?);
        for (x, y) in [(420, 80), (350, 180), (250, 300), (270, 170)] {
            fixture.draw(x, y)?;
            ensure!(stream.sample(observe)? && stream.dispatch()?.is_none());
        }
        release.send(())?;
        let obsolete = worker
            .join()
            .map_err(|_| anyhow::anyhow!("worker panicked"))?;
        ensure!(stream.finish(obsolete, observe, inject) == Err(Failure::Cancelled));
        ensure!(fixture.presses()?.is_empty(), "an obsolete action landed");

        let latest = stream.dispatch()?.context("missing latest frame")?;
        let crop = latest.region();
        ensure!(
            crop == Rect {
                x: 80,
                y: 60,
                width: 234,
                height: 154
            }
        );
        let result = stream.finish(latest.run(), observe, inject)?;
        let expected = Point { x: 290, y: 190 };
        let presses = fixture.presses()?;
        match mode {
            Mode::Preview => {
                ensure!(result == Some(Outcome::Preview(expected)) && presses.is_empty())
            }
            Mode::Execute => ensure!(
                result == Some(Outcome::Executed(expected))
                    && presses == [(expected.x, expected.y)]
            ),
        }
        ensure!(!stream.sample(observe)? && stream.dispatch()?.is_none());
        let stats = stream.stats();
        ensure!(
            (
                stats.sampled,
                stats.coalesced,
                stats.replaced,
                stats.cancelled,
                stats.full,
                stats.cropped
            ) == (7, 2, 3, 1, 1, 1)
        );
        println!(
            "{name} · {stats:?} · {crop:?} · {result:?} · {} delivered",
            presses.len()
        );
    }
    Ok(())
}

#[test]
fn continuous_preview() -> Result<()> {
    run(Mode::Preview)
}

#[test]
fn continuous_execution() -> Result<()> {
    run(Mode::Execute)
}
