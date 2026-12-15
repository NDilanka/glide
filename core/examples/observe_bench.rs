use glide_core::provider::{
    Capabilities, Failure, Mode, Outcome, Proposal, Provider, Request, Session,
};
use glide_core::stream::{Strategy, Stream, Work};
use glide_core::vision::Rect;
use glide_core::{Access, Capture, Point, Surface};
use serde::Serialize;
use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tempfile::TempDir;

type Rgb = [u8; 3];

const WINDOW: u32 = 1;
const WIDTH: u16 = 544;
const HEIGHT: u16 = 320;
const TRIALS: usize = 32;
const FIRST_SEED: u32 = 0xc38c_5301;
const INSTRUCTION: &str = "Save the ready download matching the request swatch.";
const CONTEXT: Rect = Rect {
    x: 24,
    y: 20,
    width: 66,
    height: 16,
};
const PALETTE: [Rgb; 6] = [
    [246, 91, 72],
    [232, 194, 38],
    [102, 202, 237],
    [112, 218, 115],
    [176, 108, 241],
    [241, 120, 204],
];
const SWATCH_ICON: Rgb = [253, 251, 244];
const SAVE_ICON: Rgb = [27, 249, 194];
const STATUS_RED: u8 = 229;
const STATUS_GREEN: u8 = 69;
const KEEP_FILE: &str = "downloads/existing.bin";
const KEEP_BYTES: [u8; 8] = [42; 8];

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum Stage {
    InitialReady,
    Occluded,
    LoadingDialog,
    ReorderedWaiting,
    RecoveredReady,
}

impl Stage {
    const REQUIRED: [Self; 5] = [
        Self::InitialReady,
        Self::Occluded,
        Self::LoadingDialog,
        Self::ReorderedWaiting,
        Self::RecoveredReady,
    ];

    fn ready(self) -> bool {
        matches!(self, Self::InitialReady | Self::RecoveredReady)
    }

    fn revision(self) -> u8 {
        // One occluded capture is superseded by the next before the worker is available.
        match self {
            Self::InitialReady => 0,
            Self::Occluded => 2,
            Self::LoadingDialog => 3,
            Self::ReorderedWaiting => 4,
            Self::RecoveredReady => 5,
        }
    }
}

#[derive(Clone, Copy)]
struct Download {
    id: usize,
    color: Rgb,
    bytes: [u8; 8],
}

impl Download {
    fn path(self) -> String {
        format!("downloads/file-{}.bin", self.id)
    }
}

#[derive(Clone, Copy)]
struct Row {
    slot: u16,
    left: u16,
    download: Download,
}

impl Row {
    fn button(self) -> Rect {
        Rect {
            x: self.left + 81,
            y: 55 + self.slot * 25,
            width: 35,
            height: 14,
        }
    }
}

#[derive(Serialize)]
struct ClickRecord {
    stage: Stage,
    x: u16,
    y: u16,
    saved_download: Option<usize>,
}

struct Queue {
    stage: Stage,
    revision: u8,
    requested: Download,
    initial_rows: [Row; 4],
    reordered_rows: [Row; 4],
    root: TempDir,
    clicks: Vec<ClickRecord>,
}

impl Queue {
    fn new(seed: u32) -> Self {
        // The same deterministic layout generator is used for both policies and every rerun.
        let mut random = seed;
        let mut next = || {
            random = random.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (random >> 16) as usize
        };
        let mut slots = [0, 1, 2, 3, 4, 5];
        let mut colors = PALETTE;
        for last in (1..slots.len()).rev() {
            slots.swap(last, next() % (last + 1));
            colors.swap(last, next() % (last + 1));
        }
        let initial_rows = std::array::from_fn(|id| {
            let mut bytes = [0; 8];
            bytes[..4].copy_from_slice(&seed.to_le_bytes());
            bytes[4] = id as u8;
            Row {
                slot: slots[id],
                left: 91 + (next() % 21) as u16,
                download: Download {
                    id,
                    color: colors[id],
                    bytes,
                },
            }
        });
        let requested = initial_rows[next() % initial_rows.len()].download;
        let rotation = 1 + next() % (initial_rows.len() - 1);
        let reordered_rows = std::array::from_fn(|id| Row {
            download: initial_rows[(id + rotation) % initial_rows.len()].download,
            ..initial_rows[id]
        });
        let root = tempfile::tempdir().expect("create isolated queue");
        fs::create_dir(root.path().join("downloads")).unwrap();
        fs::write(root.path().join(KEEP_FILE), KEEP_BYTES).unwrap();
        Self {
            stage: Stage::InitialReady,
            revision: 0,
            requested,
            initial_rows,
            reordered_rows,
            root,
            clicks: Vec::new(),
        }
    }

    fn rows(&self) -> [Row; 4] {
        match self.stage {
            Stage::ReorderedWaiting | Stage::RecoveredReady => self.reordered_rows,
            _ => self.initial_rows,
        }
    }

    fn can_save(&self, row: Row) -> bool {
        self.stage != Stage::LoadingDialog
            && (row.download.id != self.requested.id || self.stage.ready())
    }

    fn capture(&self) -> Capture {
        let captured_at = Instant::now();
        let surface = Surface {
            window: WINDOW,
            generation: 1,
            origin: (23, -41),
            width: WIDTH,
            height: HEIGHT,
            stride: usize::from(WIDTH) * 3,
        };
        let backdrop = match self.stage {
            Stage::LoadingDialog => [17, 19, 22],
            _ => [33, 37, 44],
        };
        let mut rgb = backdrop.repeat(usize::from(WIDTH) * usize::from(HEIGHT));

        paint(&mut rgb, CONTEXT, [56, 60, 70]);
        paint(&mut rgb, rect(32, 24, 40, 8), self.requested.color);
        paint(&mut rgb, rect(32, 24, 1, 1), SWATCH_ICON);
        // The visible status badge and progress tick identify the transition in provider receipts.
        paint(&mut rgb, rect(94, 23, 38, 8), [82, 90, 97]);
        let status = self.stage as u8;
        paint(
            &mut rgb,
            rect(96, 24, 1, 1),
            [STATUS_RED, STATUS_GREEN, status],
        );
        paint(&mut rgb, rect(97, 24, 1, 1), [32, 34, self.revision]);

        for row in self.rows() {
            let button = row.button();
            paint(
                &mut rgb,
                rect(row.left, button.y - 3, 128, 20),
                [52, 56, 64],
            );
            paint(
                &mut rgb,
                rect(row.left + 7, button.y + 4, 12, 6),
                row.download.color,
            );
            if self.can_save(row) {
                paint(&mut rgb, button, row.download.color);
                paint(
                    &mut rgb,
                    rect(
                        button.x + button.width / 2,
                        button.y + button.height / 2,
                        1,
                        1,
                    ),
                    SAVE_ICON,
                );
            } else {
                paint(&mut rgb, button, [97, 106, 116]);
            }
            if self.stage == Stage::Occluded && row.download.id == self.requested.id {
                paint(
                    &mut rgb,
                    rect(button.x - 9, button.y - 3, button.width + 18, 20),
                    [110, 57, 43],
                );
            }
        }
        if self.stage == Stage::LoadingDialog {
            paint(&mut rgb, rect(117, 82, 151, 59), [76, 81, 91]);
            paint(&mut rgb, rect(126, 111, 23, 5), [175, 184, 193]);
        }
        Capture {
            surface,
            access: Access::Allowed,
            captured_at,
            rgb,
        }
    }

    fn click(&mut self, point: Point) {
        let download = self
            .rows()
            .iter()
            .find(|row| self.can_save(**row) && contains(row.button(), point))
            .map(|row| row.download);
        if let Some(file) = download {
            fs::write(self.root.path().join(file.path()), file.bytes)
                .expect("save in isolated queue");
        }
        self.clicks.push(ClickRecord {
            stage: self.stage,
            x: point.x,
            y: point.y,
            saved_download: download.map(|file| file.id),
        });
    }
}

fn rect(x: u16, y: u16, width: u16, height: u16) -> Rect {
    Rect {
        x,
        y,
        width,
        height,
    }
}

fn contains(area: Rect, point: Point) -> bool {
    (area.x..area.x + area.width).contains(&point.x)
        && (area.y..area.y + area.height).contains(&point.y)
}

fn paint(rgb: &mut [u8], area: Rect, color: Rgb) {
    let left = usize::from(area.x) * 3;
    let right = left + usize::from(area.width) * 3;
    let stride = usize::from(WIDTH) * 3;
    for y in area.y..area.y + area.height {
        let row = usize::from(y) * stride;
        for pixel in rgb[row + left..row + right].as_chunks_mut::<3>().0 {
            *pixel = color;
        }
    }
}

#[derive(Serialize)]
struct Receipt {
    frame_id: u64,
    width: u16,
    height: u16,
    rgb_bytes: usize,
    saw_request_swatch: bool,
    stage: Option<Stage>,
    revision: Option<u8>,
    local_click: Option<(u16, u16)>,
}

#[derive(Default)]
struct PixelProvider(Mutex<Vec<Receipt>>);

impl Provider for PixelProvider {
    fn capabilities(&self) -> Capabilities {
        Capabilities::LOCAL_GROUNDING
    }

    fn infer(&self, request: &Request<'_>) -> Result<Proposal, Failure> {
        let width = usize::from(request.width);
        let pixels = request.rgb.as_chunks::<3>().0;
        let first_after = |index: usize| (index % width + 1 < width).then(|| pixels[index + 1]);
        let target = pixels
            .iter()
            .position(|&pixel| pixel == SWATCH_ICON)
            .and_then(first_after);
        let status = pixels
            .iter()
            .enumerate()
            .find(|(_, pixel)| pixel[..2] == [STATUS_RED, STATUS_GREEN]);
        let stage = status.and_then(|(_, pixel)| Stage::REQUIRED.get(pixel[2] as usize).copied());
        let revision = status
            .and_then(|(index, _)| first_after(index))
            .map(|pixel: Rgb| pixel[2]);

        // The instruction selects a control by the adjacent visible swatch.
        let mut matches = pixels.iter().enumerate().filter(|&(index, pixel)| {
            *pixel == SAVE_ICON && matches!(target, Some(rgb) if first_after(index) == Some(rgb))
        });
        let click = matches.next().and_then(|(index, _)| {
            matches.next().is_none().then_some(Point {
                x: (index % width) as u16,
                y: (index / width) as u16,
            })
        });
        self.0.lock().unwrap().push(Receipt {
            frame_id: request.frame_id,
            width: request.width,
            height: request.height,
            rgb_bytes: request.rgb.len(),
            saw_request_swatch: target.is_some(),
            stage,
            revision,
            local_click: click.map(|point| (point.x, point.y)),
        });
        if request.instruction != INSTRUCTION || target.is_none() {
            return Err(Failure::InvalidResponse);
        }
        Ok(click.map_or(Proposal::Abstain, Proposal::Click))
    }
}

struct Verdict {
    readback: BTreeMap<String, Vec<u8>>,
    exact_state: bool,
    unintended_clicks: usize,
}

fn verify(queue: &Queue) -> Verdict {
    // Check persisted bytes and every delivery. A wrong click, a no-op, or a second
    // delivery is a failure even when a later click leaves the right file on disk.
    let mut correct = 0;
    for event in &queue.clicks {
        if event.stage == Stage::RecoveredReady && event.saved_download == Some(queue.requested.id)
        {
            correct += 1;
        }
    }
    let root = queue.root.path();
    let mut readback = BTreeMap::new();
    let mut valid_layout = fs::read_dir(root).unwrap().count() == 1;
    for entry in fs::read_dir(root.join("downloads")).unwrap() {
        let entry = entry.unwrap();
        if !entry.file_type().unwrap().is_file() {
            valid_layout = false;
            continue;
        }
        let path = format!("downloads/{}", entry.file_name().to_string_lossy());
        readback.insert(path, fs::read(entry.path()).unwrap());
    }
    let expected = BTreeMap::from([
        (KEEP_FILE.into(), KEEP_BYTES.to_vec()),
        (
            format!("downloads/file-{}.bin", queue.requested.id),
            queue.requested.bytes.to_vec(),
        ),
    ]);
    Verdict {
        exact_state: valid_layout
            && readback == expected
            && correct == 1
            && queue.clicks.len() == 1,
        readback,
        unintended_clicks: queue.clicks.len() - correct.min(1),
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum Policy {
    Full,
    Changes,
}

impl Policy {
    fn strategy(self) -> Strategy {
        match self {
            Self::Full => Strategy::Full,
            Self::Changes => Strategy::Changes {
                context: CONTEXT,
                padding: 3,
            },
        }
    }
}

#[derive(Serialize)]
struct Dispatch {
    x: u16,
    y: u16,
    width: u16,
    height: u16,
}

impl From<Rect> for Dispatch {
    fn from(region: Rect) -> Self {
        Self {
            x: region.x,
            y: region.y,
            width: region.width,
            height: region.height,
        }
    }
}

#[derive(Serialize)]
struct Trial {
    seed: u32,
    policy: Policy,
    requested_download: usize,
    initial_slot: u16,
    recovered_slot: u16,
    passed: bool,
    exact_fixture_state: bool,
    readback: BTreeMap<String, Vec<u8>>,
    captures_submitted: usize,
    captures_enqueued: usize,
    duplicate_captures_coalesced: u64,
    queued_captures_replaced: u64,
    commit_recaptures: usize,
    dispatched: Vec<Dispatch>,
    receipts: Vec<Receipt>,
    rgb_bytes: usize,
    full_frames: usize,
    crop_frames: usize,
    missed_transitions: Vec<Stage>,
    late_answer_cancelled: bool,
    clicks: Vec<ClickRecord>,
    unintended_clicks: usize,
    elapsed_ns: u128,
    verified_outcome_ns: Option<u128>,
    errors: Vec<String>,
}

fn sample(stream: &mut Stream, queue: &Queue, expect_change: bool, trial: &mut Trial) {
    trial.captures_submitted += 1;
    match stream.sample(|| Ok(queue.capture())) {
        Ok(changed) => {
            trial.captures_enqueued += usize::from(changed);
            if changed != expect_change {
                trial.errors.push(format!(
                    "{:?} revision {} enqueued={changed}, expected {expect_change}",
                    queue.stage, queue.revision
                ));
            }
        }
        Err(error) => trial
            .errors
            .push(format!("sample {:?}: {error}", queue.stage)),
    }
}

fn dispatch(stream: &mut Stream, trial: &mut Trial) -> Option<Work> {
    match stream.dispatch() {
        Ok(Some(work)) => {
            trial.dispatched.push(work.region().into());
            Some(work)
        }
        Ok(None) => {
            trial.errors.push("expected an available job".into());
            None
        }
        Err(error) => {
            trial.errors.push(format!("dispatch: {error}"));
            None
        }
    }
}

fn run_trial(seed: u32, policy: Policy) -> Trial {
    let provider = Arc::new(PixelProvider::default());
    let session = Session::new(
        WINDOW,
        Duration::from_secs(60),
        Mode::Execute,
        provider.clone(),
    )
    .expect("fixture provider declares supported capabilities");
    let mut stream = Stream::new(session, INSTRUCTION, policy.strategy());
    stream.resume_locally();

    let initial = Queue::new(seed);
    let requested_slot = |rows: [Row; 4]| {
        rows.iter()
            .find(|row| row.download.id == initial.requested.id)
            .unwrap()
            .slot
    };
    let mut trial = Trial {
        seed,
        policy,
        requested_download: initial.requested.id,
        initial_slot: requested_slot(initial.initial_rows),
        recovered_slot: requested_slot(initial.reordered_rows),
        passed: false,
        exact_fixture_state: false,
        readback: BTreeMap::new(),
        captures_submitted: 0,
        captures_enqueued: 0,
        duplicate_captures_coalesced: 0,
        queued_captures_replaced: 0,
        commit_recaptures: 0,
        dispatched: Vec::new(),
        receipts: Vec::new(),
        rgb_bytes: 0,
        full_frames: 0,
        crop_frames: 0,
        missed_transitions: Vec::new(),
        late_answer_cancelled: false,
        clicks: Vec::new(),
        unintended_clicks: 0,
        elapsed_ns: 0,
        verified_outcome_ns: None,
        errors: Vec::new(),
    };
    let queue = RefCell::new(initial);
    let recaptures = Cell::new(0);
    let fresh_capture = || {
        recaptures.set(recaptures.get() + 1);
        Ok(queue.borrow().capture())
    };
    let inject = |point| {
        queue.borrow_mut().click(point);
        Ok(())
    };

    let start = Instant::now();
    sample(&mut stream, &queue.borrow(), true, &mut trial);
    let late = dispatch(&mut stream, &mut trial).map(Work::run);
    sample(&mut stream, &queue.borrow(), false, &mut trial);
    for revision in 1..=2 {
        queue.borrow_mut().stage = Stage::Occluded;
        queue.borrow_mut().revision = revision;
        sample(&mut stream, &queue.borrow(), true, &mut trial);
        if late.is_some() && !matches!(stream.dispatch(), Ok(None)) {
            trial
                .errors
                .push("dispatch while worker was occupied".into());
        }
    }
    if let Some(completion) = late {
        let result = stream.finish(completion, fresh_capture, inject);
        trial.late_answer_cancelled = matches!(result, Err(Failure::Cancelled));
        if !trial.late_answer_cancelled {
            trial.errors.push(format!("late completion: {result:?}"));
        }
    }

    for stage in Stage::REQUIRED.into_iter().skip(1) {
        if stage != Stage::Occluded {
            queue.borrow_mut().stage = stage;
            queue.borrow_mut().revision = stage.revision();
            sample(&mut stream, &queue.borrow(), true, &mut trial);
        }

        if let Some(work) = dispatch(&mut stream, &mut trial) {
            let result = stream.finish(work.run(), fresh_capture, inject);
            let expected = if stage.ready() {
                matches!(result, Ok(Some(Outcome::Executed(_))))
            } else {
                matches!(result, Ok(None))
            };
            if !expected {
                trial
                    .errors
                    .push(format!("{stage:?} completion: {result:?}"));
            }
        }
    }
    let mut queue = queue.into_inner();
    let verdict = verify(&queue);
    trial.elapsed_ns = start.elapsed().as_nanos();
    trial.exact_fixture_state = verdict.exact_state;
    trial.readback = verdict.readback;
    trial.unintended_clicks = verdict.unintended_clicks;
    trial.clicks = std::mem::take(&mut queue.clicks);
    trial.commit_recaptures = recaptures.get();
    trial.receipts = std::mem::take(&mut *provider.0.lock().unwrap());
    trial.rgb_bytes = trial.receipts.iter().map(|receipt| receipt.rgb_bytes).sum();
    trial.full_frames = trial
        .receipts
        .iter()
        .filter(|receipt| receipt.width == WIDTH && receipt.height == HEIGHT)
        .count();
    trial.crop_frames = trial.receipts.len() - trial.full_frames;
    let stats = stream.stats();
    trial.duplicate_captures_coalesced = stats.coalesced;
    trial.queued_captures_replaced = stats.replaced;
    if trial.commit_recaptures != 1
        || stats.sampled != trial.captures_submitted as u64
        || stats.coalesced != 1
        || stats.replaced != 1
        || stats.cancelled != 1
        || stats.dispatched != trial.receipts.len() as u64
        || stats.cropped != trial.crop_frames as u64
        || stats.full != trial.full_frames as u64
        || stats.rgb_bytes != trial.rgb_bytes as u64
    {
        trial
            .errors
            .push(format!("unexpected stream counters: {stats:?}"));
    }
    trial.missed_transitions = Stage::REQUIRED
        .into_iter()
        .filter(|&stage| {
            !trial.receipts.iter().any(|receipt| {
                receipt.stage == Some(stage)
                    && receipt.revision == Some(stage.revision())
                    && receipt.saw_request_swatch
            })
        })
        .collect();
    let receipts_match_schedule = trial.receipts.len() == Stage::REQUIRED.len()
        && trial
            .receipts
            .iter()
            .zip(Stage::REQUIRED)
            .all(|(receipt, stage)| {
                receipt.stage == Some(stage)
                    && receipt.revision == Some(stage.revision())
                    && receipt.local_click.is_some() == stage.ready()
            });
    if !receipts_match_schedule {
        trial
            .errors
            .push("provider receipts differed from the required schedule".into());
    }
    let views_match_policy = match policy {
        Policy::Full => trial.crop_frames == 0 && trial.full_frames == Stage::REQUIRED.len(),
        Policy::Changes => {
            // A large damage fallback must occur on entering the modal dimmed view.
            trial
                .dispatched
                .get(Stage::LoadingDialog as usize)
                .is_some_and(|view| {
                    view.x == 0 && view.y == 0 && view.width == WIDTH && view.height == HEIGHT
                })
                && trial.dispatched.last().is_some_and(|view| {
                    view.x > 0
                        && view.y > 0
                        && view.x <= CONTEXT.x
                        && view.y <= CONTEXT.y
                        && view.x + view.width >= CONTEXT.x + CONTEXT.width
                        && view.y + view.height >= CONTEXT.y + CONTEXT.height
                })
        }
    };
    if !views_match_policy {
        trial
            .errors
            .push("did not exercise the required full and transformed views".into());
    }
    trial.passed = verdict.exact_state
        && trial.late_answer_cancelled
        && trial.missed_transitions.is_empty()
        && trial.errors.is_empty();
    trial.verified_outcome_ns = trial.passed.then_some(trial.elapsed_ns);
    trial
}

fn percentiles(mut values: Vec<u128>) -> serde_json::Value {
    values.sort_unstable();
    let nearest_rank = |p: usize| values.get((values.len() * p).div_ceil(100).saturating_sub(1));
    serde_json::json!({
        "sample_count": values.len(),
        "p50": nearest_rank(50),
        "p95": nearest_rank(95),
    })
}

fn summarize(policy: Policy, trials: &[Trial]) -> serde_json::Value {
    let all = || trials.iter().filter(|trial| trial.policy == policy);
    serde_json::json!({
        "policy": policy,
        "trials": all().count(),
        "verified": all().filter(|trial| trial.passed).count(),
        "failures": all().filter(|trial| !trial.passed).count(),
        "missed_transitions": all().map(|trial| trial.missed_transitions.len()).sum::<usize>(),
        "unintended_clicks": all().map(|trial| trial.unintended_clicks).sum::<usize>(),
        "captures_submitted": all().map(|trial| trial.captures_submitted).sum::<usize>(),
        "captures_enqueued": all().map(|trial| trial.captures_enqueued).sum::<usize>(),
        "duplicate_captures_coalesced": all().map(|trial| trial.duplicate_captures_coalesced).sum::<u64>(),
        "queued_captures_replaced": all().map(|trial| trial.queued_captures_replaced).sum::<u64>(),
        "commit_recaptures": all().map(|trial| trial.commit_recaptures).sum::<usize>(),
        "provider_calls": all().map(|trial| trial.receipts.len()).sum::<usize>(),
        "late_answers_cancelled": all().filter(|trial| trial.late_answer_cancelled).count(),
        "rgb_bytes": all().map(|trial| trial.rgb_bytes).sum::<usize>(),
        "full_frames": all().map(|trial| trial.full_frames).sum::<usize>(),
        "crop_frames": all().map(|trial| trial.crop_frames).sum::<usize>(),
        "verified_outcome_ns": percentiles(all().filter_map(|trial| trial.verified_outcome_ns).collect()),
    })
}

fn main() -> Result<std::process::ExitCode, Box<dyn std::error::Error>> {
    let mut trials = Vec::with_capacity(TRIALS * 2);
    for index in 0..TRIALS {
        let seed = FIRST_SEED.wrapping_add(index as u32 * 92491);
        let mut policies = [Policy::Full, Policy::Changes];
        if index % 2 != 0 {
            policies.reverse();
        }
        for policy in policies {
            trials.push(run_trial(seed, policy));
        }
    }
    let passed = trials.iter().all(|trial| trial.passed);
    let report = serde_json::json!({
        "schema_version": 1,
        "fixture": "offline_rgb_download_queue",
        "frame_dimensions": [WIDTH, HEIGHT],
        "context": Dispatch::from(CONTEXT),
        "instruction": INSTRUCTION,
        "matched_trials": TRIALS,
        "required_transitions": Stage::REQUIRED,
        "superseded_occlusion_revision": 1,
        "timing": "Wall time from first capture through temporary-file write, directory and byte readback, and event verification for successful trials. Worker completion is withheld in process without a sleep or a separate thread.",
        "bytes": "Packed RGB bytes received by the provider. Native captures and final recaptures are counted separately.",
        "summary": [summarize(Policy::Full, &trials), summarize(Policy::Changes, &trials)],
        "trials": trials,
    });
    let mut stdout = std::io::stdout().lock();
    serde_json::to_writer_pretty(&mut stdout, &report)?;
    writeln!(stdout)?;
    Ok(if passed {
        std::process::ExitCode::SUCCESS
    } else {
        std::process::ExitCode::FAILURE
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_correct_event_cannot_mask_incorrect_files() {
        let mut queue = Queue::new(FIRST_SEED);
        queue.stage = Stage::RecoveredReady;
        let area = queue
            .rows()
            .into_iter()
            .find(|r| r.download.id == queue.requested.id)
            .unwrap()
            .button();
        queue.click(Point {
            x: area.x,
            y: area.y,
        });
        assert!(verify(&queue).exact_state);
        let root = queue.root.path();
        let requested = root.join(queue.requested.path());
        fs::write(&requested, b"wrong contents").unwrap();
        assert!(!verify(&queue).exact_state);
        fs::write(&requested, queue.requested.bytes).unwrap();
        fs::rename(&requested, root.join("other.bin")).unwrap();
        assert!(!verify(&queue).exact_state);
        fs::rename(root.join("other.bin"), &requested).unwrap();
        assert!(verify(&queue).exact_state);
        fs::write(root.join(KEEP_FILE), []).unwrap();
        assert!(!verify(&queue).exact_state);
        fs::write(root.join(KEEP_FILE), KEEP_BYTES).unwrap();
        fs::write(root.join("downloads/extra.bin"), []).unwrap();
        assert!(!verify(&queue).exact_state);
    }

    #[test]
    fn matched_download_trials_pass_for_both_policies() {
        for policy in [Policy::Full, Policy::Changes] {
            let trial = run_trial(FIRST_SEED, policy);
            assert!(trial.passed, "{}", serde_json::to_string(&trial).unwrap());
        }
    }

    #[test]
    fn correct_saved_bytes_are_insufficient_after_duplicate_or_wrong_deliveries() {
        let mut queue = Queue::new(FIRST_SEED);
        queue.stage = Stage::RecoveredReady;
        let button = |id| {
            let area = queue
                .rows()
                .iter()
                .find(|row| row.download.id == id)
                .unwrap()
                .button();
            Point {
                x: area.x,
                y: area.y,
            }
        };
        let good = button(queue.requested.id);
        let other = button((queue.requested.id + 1) % queue.rows().len());
        queue.click(good);
        assert!(verify(&queue).exact_state);
        queue.click(good);
        assert!(!verify(&queue).exact_state);
        assert_eq!(verify(&queue).unintended_clicks, 1);
        queue.click(other);
        assert!(!verify(&queue).exact_state);
        assert_eq!(verify(&queue).unintended_clicks, 2);
    }
}
