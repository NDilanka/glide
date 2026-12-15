//! Pixel-only controller for the isolated browser benchmark. Neither URLs,
//! DOM handles nor scoring data enter this process. Only the host can deliver.
use glide_core::provider::{
    Capabilities, Failure, Mode, Outcome, Proposal, Provider, Request, Session,
};
use glide_core::stream::{Strategy, Stream};
use glide_core::{Access, Capture, Denied, Point, Surface};
use serde::Deserialize;
use serde_json::{Value, json};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdout, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const SCREEN: Surface = Surface {
    window: 1,
    generation: 1,
    origin: (0, 0),
    width: 900,
    height: 600,
    stride: 2700,
};

struct Worker {
    child: Child,
    output: BufReader<ChildStdout>,
    records: Vec<Value>,
}

impl Drop for Worker {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let _ = self.child.wait();
    }
}

struct Local(Mutex<Worker>);

#[derive(Deserialize)]
struct Reply {
    point: Option<[u16; 2]>,
    confidence: Option<f64>,
    transcription: Option<String>,
    status: String,
}

impl Provider for Local {
    fn capabilities(&self) -> Capabilities {
        Capabilities::LOCAL_GROUNDING
    }
    fn infer(&self, r: &Request<'_>) -> Result<Proposal, Failure> {
        let mut worker = self.0.lock().map_err(|_| Failure::Unavailable)?;
        let started = Instant::now();
        let w = worker.child.stdin.as_mut().ok_or(Failure::Unavailable)?;
        let header = json!({"instruction": r.instruction, "width": r.width, "height": r.height});
        writeln!(w, "{header}")
            .and_then(|_| w.write_all(r.rgb))
            .and_then(|_| w.flush())
            .map_err(|_| Failure::Unavailable)?;
        let mut line = String::new();
        let n = worker
            .output
            .by_ref()
            .take(4097)
            .read_line(&mut line)
            .map_err(|_| Failure::Unavailable)?;
        if n == 0 || n > 4096 || !line.ends_with('\n') {
            return Err(Failure::InvalidResponse);
        }
        let reply: Reply = serde_json::from_str(&line).map_err(|_| Failure::InvalidResponse)?;
        worker.records.push(
            json!({"frame":r.frame_id, "inference_us":started.elapsed().as_micros(),
            "confidence":reply.confidence, "transcription":reply.transcription, "point":reply.point,
            "status":reply.status,"cancelled":r.cancelled()}),
        );
        match (reply.status.as_str(), reply.point) {
            ("match", Some([x, y])) => Ok(Proposal::Click(Point { x, y })),
            ("abstain", None) => Ok(Proposal::Abstain),
            _ => Err(Failure::Unavailable),
        }
    }
}

fn emit(value: Value) -> io::Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")?;
    out.flush()
}

fn capture(op: &str) -> Result<Capture, Denied> {
    let captured_at = Instant::now();
    let mut rgb = vec![0; SCREEN.stride * usize::from(SCREEN.height)];
    emit(json!({"op":op}))
        .and_then(|_| io::stdin().read_exact(&mut rgb))
        .map_err(|_| Denied::BackendLost)?;
    Ok(Capture {
        surface: SCREEN,
        access: Access::Allowed,
        captured_at,
        rgb,
    })
}

fn deliver(point: Point) -> Result<(), Denied> {
    let mut ack = [0];
    emit(json!({"op":"click", "x":point.x,"y":point.y}))
        .and_then(|_| io::stdin().read_exact(&mut ack))
        .map_err(|_| Denied::BackendLost)?;
    match ack {
        [1] => Ok(()),
        [0] => Err(Denied::Expired),
        [2] => Err(Denied::Revoked),
        _ => Err(Denied::BackendLost),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Trial {
    instruction: String,
    continuous: bool,
    execute: bool,
    /// Give a fast answer a chance to finish before starting another blocking capture.
    #[serde(default)]
    sample_wait_ms: u16,
}

fn run(trial: Trial, provider: Arc<Local>) -> Result<Value, Failure> {
    let mode = if trial.execute {
        Mode::Execute
    } else {
        Mode::Preview
    };
    let budget = Duration::from_secs(4);
    let session = Session::new(1, budget, mode, provider.clone())?;
    let mut stream = Stream::new(session, &trial.instruction, Strategy::Full);
    stream.resume_locally();
    let start = Instant::now();
    let mut concurrent = 0;
    let result = loop {
        if start.elapsed() >= budget {
            break "timeout";
        }
        if !stream.queued() {
            stream.sample(|| capture("capture"))?;
        }
        let Some(job) = stream.dispatch()? else {
            continue;
        };
        let completion = if trial.continuous {
            use std::sync::mpsc::{RecvTimeoutError, sync_channel};
            let wait = Duration::from_millis(u64::from(trial.sample_wait_ms.min(250)));
            let (tx, rx) = sync_channel(1);
            thread::spawn(move || {
                let _ = tx.send(job.run());
            });
            loop {
                if start.elapsed() >= budget {
                    // Drain this call before the next trial can use the same worker.
                    break rx.recv().map_err(|_| Failure::Unavailable)?;
                }
                match rx.recv_timeout(wait.min(budget.saturating_sub(start.elapsed()))) {
                    Ok(answer) => break answer,
                    Err(RecvTimeoutError::Disconnected) => return Err(Failure::Unavailable),
                    Err(RecvTimeoutError::Timeout) => {
                        if start.elapsed() < budget {
                            stream.sample(|| capture("capture"))?;
                            concurrent += 1;
                        }
                    }
                }
            }
        } else {
            job.run()
        };
        if start.elapsed() >= budget {
            break "timeout";
        }
        let checked = || {
            let fresh = capture("recapture")?;
            if start.elapsed() >= budget {
                return Err(Denied::Expired);
            }
            Ok(fresh)
        };
        match stream.finish(completion, checked, |point| {
            if start.elapsed() >= budget {
                return Err(Denied::Expired);
            }
            deliver(point)
        }) {
            Ok(Some(Outcome::Executed(_))) => break "delivered",
            Ok(Some(Outcome::Preview(_))) => break "preview",
            Ok(None) | Err(Failure::Cancelled | Failure::Policy(Denied::PixelsChanged)) => (),
            Err(Failure::Policy(Denied::Expired)) => break "timeout",
            Err(Failure::Policy(Denied::Revoked)) => break "stopped",
            Err(error) => return Err(error),
        }
    };
    let s = stream.stats();
    let records = std::mem::take(&mut provider.0.lock().unwrap().records);
    Ok(
        json!({"op":"result","outcome":result,"samples":s.sampled, "concurrent_samples":concurrent,
        "coalesced":s.coalesced,"dispatched":s.dispatched,"replaced":s.replaced,"cancelled":s.cancelled,
        "calls":records,"elapsed_us":start.elapsed().as_micros()}),
    )
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args_os().skip(1);
    let python = args.next().ok_or("expected a Python interpreter")?;
    let mut child = Command::new(python)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut output = BufReader::new(child.stdout.take().unwrap());
    let mut ready = String::new();
    output.read_line(&mut ready)?;
    if ready.trim_end() != "ready" {
        return Err("model initialization failed".into());
    }
    emit(json!({"op":"ready"}))?;
    let provider = Arc::new(Local(Mutex::new(Worker {
        child,
        output,
        records: Vec::new(),
    })));
    loop {
        let mut line = String::new();
        if io::stdin().read_line(&mut line)? == 0 {
            return Ok(());
        }
        let trial = serde_json::from_str(&line)?;
        emit(run(trial, provider.clone())?)?;
    }
}
