//! Synthetic-only control demo. There is deliberately no display argument.
#[cfg(target_os = "linux")]
mod continuous;
#[cfg(target_os = "linux")]
mod models;
#[cfg(target_os = "linux")]
mod x11;

#[cfg(not(target_os = "linux"))]
fn main() {
    eprintln!("The disposable X11 fixture requires Linux and Xvfb.");
    std::process::exit(1);
}

#[cfg(target_os = "linux")]
fn main() -> anyhow::Result<()> {
    use glide_core::provider::Mode;
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let (run, flags): (fn(Mode) -> anyhow::Result<()>, _) = match args.as_slice() {
        [flag, rest @ ..] if flag == "--continuous" => (continuous::run, rest),
        [flag, rest @ ..] if flag == "--guarded-input" => (x11::form::run, rest),
        args => (demo::run, args),
    };
    let mode = match flags {
        [] => Mode::Preview,
        [flag] if flag == "--execute-fixture" => Mode::Execute,
        _ => anyhow::bail!(
            "usage: glide-fixture [--continuous | --guarded-input] [--execute-fixture]"
        ),
    };
    run(mode)
}

#[cfg(target_os = "linux")]
mod demo {
    use super::{models, x11::Fixture};
    use anyhow::{Context, Result, ensure};
    use glide_core::provider::{Failure, Mode, Outcome, Session};
    use glide_core::{Access, Capture, Denied, Point, Surface};
    use std::time::{Duration, Instant};

    // Opaque scope of this fixture instance, never a user-supplied X window.
    pub(super) const SURFACE: Surface = Surface {
        window: 1,
        generation: 1,
        origin: (0, 0),
        width: 640,
        height: 480,
        stride: 640 * 3,
    };

    pub(super) fn capture(fixture: &Fixture) -> Result<Capture, Denied> {
        let captured_at = Instant::now();
        let rgb = fixture.capture().map_err(|_| Denied::BackendLost)?;
        Ok(Capture {
            surface: SURFACE,
            access: Access::Allowed,
            captured_at,
            rgb,
        })
    }

    pub(super) fn run(mode: Mode) -> Result<()> {
        for (name, adapter) in models::providers() {
            let mut session = Session::new(SURFACE.window, Duration::from_secs(5), mode, adapter)?;
            session.resume_locally();
            let fixture = Fixture::for_session(mode, session.stop_handle())?;
            let inject = |p: Point| fixture.click(p.x, p.y).map_err(|_| Denied::BackendLost);
            let capture = || capture(&fixture);
            let predict = |s: &mut Session| -> Result<_> {
                s.begin("Locate the blue button", capture)?
                    .run()?
                    .context("target missing")
            };
            // Independently compare the prediction and delivered events with fixture truth.
            for (x, y) in [(0, 0), (419, 107), (600, 440)] {
                fixture.draw(x, y)?;
                let expected = Point {
                    x: x + 20,
                    y: y + 20,
                };
                let pending = predict(&mut session)?;
                let outcome = session.commit(pending, capture, inject)?;
                let presses = fixture.presses()?;
                match mode {
                    Mode::Preview => {
                        ensure!(outcome == Outcome::Preview(expected) && presses.is_empty())
                    }
                    Mode::Execute => ensure!(
                        outcome == Outcome::Executed(expected)
                            && presses == [(expected.x, expected.y)]
                    ),
                }
                println!("{name} · {outcome:?} · {} delivered", presses.len());
            }
            let old = predict(&mut session)?;
            fixture.draw(120, 170)?;
            ensure!(
                session.commit(old, capture, inject) == Err(Failure::Policy(Denied::PixelsChanged))
            );
            ensure!(fixture.presses()?.is_empty(), "a stale click landed");
            let pending = predict(&mut session)?;
            session.stop_handle().revoke();
            session.resume_locally();
            ensure!(
                session.commit(pending, capture, inject) == Err(Failure::Policy(Denied::Revoked))
            );
            ensure!(fixture.presses()?.is_empty(), "a cancelled click landed");
            println!("{name} · moved target and revoked proposal · zero clicks");
        }
        Ok(())
    }

    #[test]
    fn preview_delivers_no_input() -> Result<()> {
        run(Mode::Preview)
    }

    #[test]
    fn isolated_end_to_end() -> Result<()> {
        run(Mode::Execute)
    }
}
