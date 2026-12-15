//! Capture-side scheduler. Only Work crosses to the inference worker.
//! Pull at most one job, keep sampling, then return its Completion to finish.
use crate::provider::{Failure, Job, Outcome, Pending, Provider, Session};
use crate::vision::{Rect, changes, same_pixels};
use crate::{Capture, Denied, Point, Stop};
use std::sync::{Arc, Weak};
use std::time::{Duration, Instant};

#[derive(Clone, Copy, Debug)]
pub enum Strategy {
    Full,
    /// Include the pinned visual context (e.g. an instruction banner) on every
    /// request. A context that does not fit the current surface forces full views.
    Changes {
        context: Rect,
        padding: u16,
    },
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Stats {
    pub sampled: u64,
    pub coalesced: u64,
    pub replaced: u64,
    pub dispatched: u64,
    pub cancelled: u64,
    pub full: u64,
    pub cropped: u64,
    pub rgb_bytes: u64,
}

#[must_use = "run on an inference worker and return the completion to the stream"]
pub struct Work {
    ticket: Arc<()>,
    region: Rect,
    job: Job,
}

impl Work {
    pub fn region(&self) -> Rect {
        self.region
    }
    pub fn run(self) -> Completion {
        Completion {
            ticket: self.ticket,
            result: self.job.run_region(self.region),
        }
    }
}

#[must_use = "finish on the capture side, with a fresh view"]
pub struct Completion {
    ticket: Arc<()>,
    result: Result<Option<Pending>, Failure>,
}

pub struct Stream {
    session: Session,
    instruction: String,
    strategy: Strategy,
    // Last dispatched full-resolution source, also held by the supervisor.
    base: Option<Arc<Capture>>,
    // A single overwrite slot, independent of the inference thread.
    queued: Option<Capture>,
    active: Option<Weak<()>>,
    last_sample: Instant,
    last_full: Option<Instant>,
    crop_streak: u8,
    stats: Stats,
}

impl Stream {
    pub fn new(mut session: Session, instruction: &str, strategy: Strategy) -> Self {
        session.invalidate();
        Self {
            session,
            instruction: instruction.to_owned(),
            strategy,
            base: None,
            queued: None,
            active: None,
            last_sample: Instant::now(),
            last_full: None,
            crop_streak: 0,
            stats: Stats::default(),
        }
    }

    pub fn stats(&self) -> Stats {
        self.stats
    }
    pub fn queued(&self) -> bool {
        self.session.active() && self.queued.is_some()
    }
    pub fn stop_handle(&self) -> Stop {
        self.session.stop_handle()
    }
    pub fn resume_locally(&mut self) {
        self.reset();
        self.session.resume_locally();
        self.last_sample = Instant::now();
    }
    pub fn switch(&mut self, provider: Arc<dyn Provider>) -> Result<(), Failure> {
        self.reset();
        self.session.switch(provider)
    }

    /// A new authorization can start fresh without waiting on a revoked provider.
    fn reset(&mut self) {
        self.clear_frames();
        if self.active.take().is_some() {
            self.stats.cancelled += 1;
        }
    }

    /// Keep the worker slot occupied across a temporary gap, but discard all
    /// buffered pixels. Never accept an older capture after a gap.
    fn clear_frames(&mut self) {
        self.session.invalidate();
        self.queued = None;
        self.base = None;
        self.last_sample = Instant::now();
        self.last_full = None;
        self.crop_streak = 0;
    }

    fn reap_abandoned(&mut self) {
        if self.active.as_ref().is_some_and(|t| t.strong_count() == 0) {
            self.stats.cancelled += 1;
            self.active = None;
            self.session.invalidate();
            self.base = None;
        }
    }

    /// Returns true for a new useful observation. Duplicates refresh queued
    /// timestamps but never extend an already issued action's deadline.
    pub fn sample(
        &mut self,
        capture: impl FnOnce() -> Result<Capture, Denied>,
    ) -> Result<bool, Failure> {
        self.reap_abandoned();
        let frame = self
            .session
            .sample(capture)
            .inspect_err(|_| self.clear_frames())?;
        if frame.captured_at <= self.last_sample {
            self.clear_frames();
            return Err(Denied::StaleFrame.into());
        }
        self.last_sample = frame.captured_at;
        self.stats.sampled += 1;
        if let Some(prev) = self.queued.as_ref().or(self.base.as_deref()) {
            if prev.surface != frame.surface {
                // Even if geometry changes back before dispatch, the old base is gone.
                self.base = None;
            } else if same_pixels(prev, &frame) {
                if self.queued.is_some() {
                    self.queued = Some(frame);
                }
                self.stats.coalesced += 1;
                return Ok(false);
            }
        }
        // Mark the active answer invalid even on A -> B -> A. Do not start a
        // second inference until the worker has returned or dropped its ticket.
        self.session.invalidate();
        if self.queued.replace(frame).is_some() {
            self.stats.replaced += 1;
        }
        Ok(true)
    }

    fn region(&self, frame: &Capture) -> Result<Rect, Denied> {
        let surface = frame.surface;
        let full = Rect::full(surface);
        let (Strategy::Changes { context, padding }, Some(base), Some(last)) =
            (self.strategy, self.base.as_deref(), self.last_full)
        else {
            return Ok(full);
        };
        if self.crop_streak >= 8
            || frame.captured_at.saturating_duration_since(last) >= Duration::from_secs(2)
            || context.width == 0
            || context.height == 0
            || context
                .x
                .checked_add(context.width)
                .is_none_or(|x| x > surface.width)
            || context
                .y
                .checked_add(context.height)
                .is_none_or(|y| y > surface.height)
            || base.surface != surface
        {
            return Ok(full);
        }
        // Compare to the last dispatch, not the last overwritten queue entry.
        let Some(damage) = changes(base, frame)? else {
            return Ok(full);
        };
        let region = damage.padded(padding, surface).union(context);
        if (region.area() as u64) * 4 >= (full.area() as u64) * 3 {
            Ok(full)
        } else {
            Ok(region)
        }
    }

    pub fn dispatch(&mut self) -> Result<Option<Work>, Failure> {
        if !self.session.active() {
            self.reset();
            return Err(Denied::Paused.into());
        }
        self.reap_abandoned();
        if self.active.is_some() {
            return Ok(None);
        }
        let Some(frame) = self.queued.take() else {
            return Ok(None);
        };
        let region = self.region(&frame)?;
        let job = self
            .session
            .begin(&self.instruction, || Ok(frame))
            .inspect_err(|_| self.reset())?;
        let source = job.source();
        if region == Rect::full(source.surface) {
            self.stats.full += 1;
            self.last_full = Some(source.captured_at);
            self.crop_streak = 0;
        } else {
            self.stats.cropped += 1;
            self.crop_streak += 1;
        }
        self.stats.dispatched += 1;
        self.stats.rgb_bytes += region.area() as u64 * 3;
        self.base = Some(source);
        let ticket = Arc::new(());
        self.active = Some(Arc::downgrade(&ticket));
        Ok(Some(Work {
            ticket,
            region,
            job,
        }))
    }

    /// Complete only our current job. An old or foreign ticket cannot consume
    /// another job's permit. Revalidate against an uncropped, newer capture.
    pub fn finish(
        &mut self,
        completion: Completion,
        recapture: impl FnOnce() -> Result<Capture, Denied>,
        inject: impl FnOnce(Point) -> Result<(), Denied>,
    ) -> Result<Option<Outcome>, Failure> {
        if !self
            .active
            .as_ref()
            .is_some_and(|t| t.ptr_eq(&Arc::downgrade(&completion.ticket)))
        {
            return Err(Failure::Cancelled);
        }
        self.active = None;
        if !self.session.active() {
            self.stats.cancelled += 1;
            self.reset();
            return Err(Failure::Cancelled);
        }
        if self.queued.is_some() || self.base.is_none() {
            self.stats.cancelled += 1;
            return Err(Failure::Cancelled);
        }
        let result = match completion.result {
            Err(e) => Err(e),
            Ok(None) => {
                // A crop may lack context. Try a full view at the next sample.
                if self.crop_streak > 0 {
                    self.base = None;
                }
                Ok(None)
            }
            Ok(Some(pending)) => {
                let last = &mut self.last_sample;
                self.session
                    .commit(
                        pending,
                        || {
                            let fresh = recapture()?;
                            if fresh.captured_at <= *last {
                                return Err(Denied::StaleFrame);
                            }
                            *last = fresh.captured_at;
                            Ok(fresh)
                        },
                        inject,
                    )
                    .map(Some)
            }
        };
        self.session.invalidate();
        if let Err(reason) = result {
            if reason == Failure::Cancelled {
                self.stats.cancelled += 1;
            }
            self.reset();
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::adapters::PixelText;
    use crate::provider::{Mode, Request};
    use crate::{Access, Surface};

    const SURFACE: Surface = Surface {
        window: 7,
        generation: 1,
        origin: (-8, 13),
        width: 12,
        height: 8,
        stride: 36,
    };
    const PIN: Rect = Rect {
        x: 2,
        y: 1,
        width: 1,
        height: 1,
    };

    fn frame(marker: u8) -> Capture {
        let mut rgb = vec![0; SURFACE.stride * 8];
        rgb[3 * SURFACE.stride + 4 * 3] = marker;
        Capture {
            surface: SURFACE,
            access: Access::Allowed,
            captured_at: Instant::now(),
            rgb,
        }
    }

    fn stream(pin: Rect, response: &'static str) -> Stream {
        let provider = PixelText(move |r: &Request<'_>| {
            assert_eq!(r.surface_size, (12, 8));
            assert_eq!(r.region.area() * 3, r.rgb.len());
            Ok(response.to_owned())
        });
        let session = Session::new(
            7,
            Duration::from_secs(30),
            Mode::Preview,
            Arc::new(provider),
        )
        .unwrap();
        let mut stream = Stream::new(
            session,
            "select",
            Strategy::Changes {
                context: pin,
                padding: 0,
            },
        );
        stream.resume_locally();
        stream
    }

    fn next(stream: &mut Stream, marker: u8) -> Work {
        assert!(stream.sample(|| Ok(frame(marker))).unwrap());
        stream.dispatch().unwrap().unwrap()
    }

    fn preview(stream: &mut Stream, marker: u8) -> Rect {
        let job = next(stream, marker);
        let region = job.region();
        let expected = Point {
            x: region.x,
            y: region.y,
        };
        assert_eq!(
            stream.finish(job.run(), || Ok(frame(marker)), |_| panic!()),
            Ok(Some(Outcome::Preview(expected)))
        );
        region
    }

    #[test]
    fn crop_chain_and_elapsed_time_force_independent_full_refreshes() {
        let mut s = stream(PIN, "CLICK 0 0");
        assert_eq!(preview(&mut s, 0), Rect::full(SURFACE));
        let crop = Rect {
            width: 3,
            height: 3,
            ..PIN
        };
        for marker in 1..=8 {
            assert_eq!(preview(&mut s, marker), crop);
        }
        assert_eq!(preview(&mut s, 9), Rect::full(SURFACE));
        assert_eq!(preview(&mut s, 10), crop);
        s.last_full = Some(Instant::now() - Duration::from_secs(2));
        assert_eq!(preview(&mut s, 11), Rect::full(SURFACE));
        assert_eq!(s.stats.rgb_bytes, 3 * (3 * 96 + 9 * 9));
    }

    #[test]
    fn invalid_context_or_three_quarters_coverage_uses_full_view() {
        for pin in [
            Rect { width: 0, ..PIN },
            Rect { x: u16::MAX, ..PIN },
            Rect {
                x: 0,
                y: 0,
                width: 9,
                height: 8,
            },
        ] {
            let mut s = stream(pin, "CLICK 0 0");
            preview(&mut s, 0);
            assert_eq!(preview(&mut s, 1), Rect::full(SURFACE));
        }
    }

    #[test]
    fn cropped_abstention_retries_unchanged_pixels_once_at_full_size() {
        let mut s = stream(PIN, "NOOP");
        for (marker, full) in [(0, true), (1, false), (1, true)] {
            let work = next(&mut s, marker);
            assert_eq!(work.region() == Rect::full(SURFACE), full);
            assert_eq!(s.finish(work.run(), || panic!(), |_| panic!()), Ok(None));
        }
        assert!(!s.sample(|| Ok(frame(1))).unwrap());
        assert!(!s.queued());
    }

    #[test]
    fn point_inside_surface_but_outside_crop_is_denied_before_commit() {
        let mut s = stream(PIN, "CLICK 3 0");
        let job = next(&mut s, 0);
        s.finish(job.run(), || Ok(frame(0)), |_| panic!()).unwrap();
        let crop = next(&mut s, 1);
        assert_eq!(crop.region().width, 3);
        assert_eq!(
            s.finish(crop.run(), || panic!(), |_| panic!()),
            Err(Failure::InvalidResponse)
        );
        assert_eq!(next(&mut s, 1).region(), Rect::full(SURFACE));
    }

    #[test]
    fn a_temporary_gap_cannot_bypass_worker_limit() {
        let mut s = stream(PIN, "CLICK 0 0");
        let obsolete = next(&mut s, 0).run();
        assert_eq!(
            s.sample(|| Err(Denied::Protected)),
            Err(Denied::Protected.into())
        );
        assert!(s.sample(|| Ok(frame(1))).unwrap());
        assert!(s.dispatch().unwrap().is_none());
        assert_eq!(
            s.finish(obsolete, || panic!(), |_| panic!()),
            Err(Failure::Cancelled)
        );
        assert_eq!(s.dispatch().unwrap().unwrap().region(), Rect::full(SURFACE));
    }

    #[test]
    fn dropping_work_or_completion_releases_slot_and_removes_base() {
        let mut s = stream(PIN, "CLICK 0 0");
        let abandoned = next(&mut s, 0);
        assert!(s.sample(|| Ok(frame(1))).unwrap());
        drop(abandoned);
        let second = s.dispatch().unwrap().unwrap();
        assert_eq!(second.region(), Rect::full(SURFACE));
        drop(second.run());
        assert_eq!(preview(&mut s, 1), Rect::full(SURFACE));
        assert_eq!(s.stats.cancelled, 2);
    }

    #[test]
    fn replays_cannot_cross_a_resume_or_discard_the_timestamp_floor() {
        let mut s = stream(PIN, "CLICK 0 0");
        let old = frame(0);
        s.stop_handle().revoke();
        s.resume_locally();
        assert_eq!(s.sample(|| Ok(old)), Err(Denied::StaleFrame.into()));
        let old = frame(1);
        let even_older = frame(2);
        let work = next(&mut s, 3);
        for stale in [even_older, old] {
            assert_eq!(s.sample(|| Ok(stale)), Err(Denied::StaleFrame.into()));
        }
        assert_eq!(
            s.finish(work.run(), || panic!(), |_| panic!()),
            Err(Failure::Cancelled)
        );
        assert_eq!(preview(&mut s, 4), Rect::full(SURFACE));
    }

    #[test]
    fn duplicate_observation_still_advances_recapture_floor() {
        let mut s = stream(PIN, "CLICK 0 0");
        let pending = next(&mut s, 0).run();
        let old = frame(0);
        assert!(!s.sample(|| Ok(frame(0))).unwrap());
        assert_eq!(
            s.finish(pending, || Ok(old), |_| panic!()),
            Err(Denied::StaleFrame.into())
        );
    }
}
