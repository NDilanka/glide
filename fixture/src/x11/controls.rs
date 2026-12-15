//! Host-owned controls on the fixture's private X server. Only the target XID is observed.
use super::{DEPTH, HEIGHT, WIDTH};
use anyhow::{Result, ensure};
use glide_core::Stop;
use std::sync::{Arc, Mutex, mpsc};
use std::thread::{self, JoinHandle};
use std::time::Duration;
use x11rb::connection::Connection;
use x11rb::protocol::Event;
use x11rb::protocol::xproto::{
    ConnectionExt as _, CreateGCAux, CreateWindowAux, EventMask, MapState, Rectangle, Window,
    WindowClass,
};
use x11rb::rust_connection::RustConnection;

pub(super) const BAR_HEIGHT: u16 = 40;
const RED: u32 = 0xa8202c;
const WHITE: u32 = 0xffffff;

pub(super) struct ControlBar {
    pub window: Window,
    input: Arc<Input>,
    shutdown: mpsc::Sender<()>,
    listener: Option<JoinHandle<()>>,
}

struct Input {
    conn: Arc<RustConnection>,
    target: Window,
    bar: Window,
    stop: Stop,
    events: Mutex<Events>,
}

#[derive(Default)]
struct Events {
    interrupted: bool,
    target_presses: Vec<(u16, u16)>,
}

impl ControlBar {
    pub fn start(
        conn: Arc<RustConnection>,
        root: Window,
        target: Window,
        stop: Stop,
        editing: bool,
    ) -> Result<Self> {
        conn.change_window_attributes(
            target,
            &x11rb::protocol::xproto::ChangeWindowAttributesAux::new().event_mask(
                EventMask::BUTTON_PRESS
                    | EventMask::KEY_PRESS
                    | EventMask::POINTER_MOTION
                    | EventMask::FOCUS_CHANGE
                    | EventMask::STRUCTURE_NOTIFY,
            ),
        )?
        .check()?;
        let window = conn.generate_id()?;
        let background = conn.generate_id()?;
        let gc = conn.generate_id()?;
        conn.create_pixmap(DEPTH, background, root, WIDTH, BAR_HEIGHT)?
            .check()?;
        conn.create_gc(gc, background, &CreateGCAux::new().foreground(RED))?
            .check()?;
        conn.poly_fill_rectangle(
            background,
            gc,
            &[Rectangle {
                x: 0,
                y: 0,
                width: WIDTH,
                height: BAR_HEIGHT,
            }],
        )?
        .check()?;
        conn.change_gc(
            gc,
            &x11rb::protocol::xproto::ChangeGCAux::new()
                .foreground(WHITE)
                .background(RED),
        )?
        .check()?;
        conn.image_text8(
            background,
            gc,
            16,
            25,
            if editing {
                b"STOP   |   Click here to stop Glide"
            } else {
                b"STOP PREVIEW   |   Click here to stop Glide"
            },
        )?
        .check()?;
        // Server-painted backing keeps the control visible through exposure and repaint.
        conn.create_window(
            DEPTH,
            window,
            root,
            0,
            HEIGHT as i16,
            WIDTH,
            BAR_HEIGHT,
            0,
            WindowClass::INPUT_OUTPUT,
            x11rb::COPY_FROM_PARENT,
            &CreateWindowAux::new()
                .background_pixmap(background)
                .override_redirect(1)
                .event_mask(EventMask::BUTTON_PRESS | EventMask::STRUCTURE_NOTIFY),
        )?
        .check()?;
        conn.free_gc(gc)?.check()?;
        conn.free_pixmap(background)?.check()?;
        conn.map_window(window)?.check()?;
        let input = Arc::new(Input {
            conn,
            target,
            bar: window,
            stop,
            events: Mutex::default(),
        });
        let monitor = input.clone();
        let (shutdown, end) = mpsc::channel();
        let listener = thread::Builder::new()
            .name("glide-native-stop".to_owned())
            .spawn(move || {
                loop {
                    if monitor.drain().is_err() {
                        monitor.stop.revoke();
                        break;
                    }
                    if end.recv_timeout(Duration::from_millis(5))
                        != Err(mpsc::RecvTimeoutError::Timeout)
                    {
                        break;
                    }
                }
            })?;
        Ok(Self {
            window,
            input,
            shutdown,
            listener: Some(listener),
        })
    }

    pub fn validate(&self, conn: &RustConnection) -> Result<()> {
        // A capture holds an X server grab. Drain all earlier input before each
        // observation and commit recapture, even if the listener hasn't run yet.
        self.input.drain()?;
        ensure!(
            !self.input.lock()?.interrupted,
            "native preview was stopped"
        );
        let geometry = conn.get_geometry(self.window)?.reply()?;
        ensure!(
            conn.get_window_attributes(self.window)?.reply()?.map_state == MapState::VIEWABLE
                && (
                    geometry.x,
                    geometry.y,
                    geometry.width,
                    geometry.height,
                    geometry.border_width
                ) == (0, HEIGHT as i16, WIDTH, BAR_HEIGHT, 0)
                && conn.query_tree(self.window)?.reply()?.children.is_empty(),
            "native Stop control is unavailable"
        );
        Ok(())
    }

    pub fn take_presses(&self) -> Result<Vec<(u16, u16)>> {
        self.input.conn.get_input_focus()?.reply()?;
        self.input.drain()?;
        Ok(std::mem::take(&mut self.input.lock()?.target_presses))
    }
}

impl Drop for ControlBar {
    fn drop(&mut self) {
        self.input.stop.revoke();
        let _ = self.shutdown.send(());
        if let Some(thread) = self.listener.take() {
            let _ = thread.join();
        }
    }
}

impl Input {
    fn lock(&self) -> Result<std::sync::MutexGuard<'_, Events>> {
        self.events
            .lock()
            .map_err(|_| anyhow::anyhow!("native control event lock was poisoned"))
    }

    fn drain(&self) -> Result<()> {
        let mut state = self.lock()?;
        while let Some(event) = self.conn.poll_for_event()? {
            if state.interrupted {
                continue;
            }
            let interrupt = match event {
                Event::ButtonPress(e) if e.event == self.bar => e.detail == 1,
                Event::ButtonPress(e) if e.event == self.target => {
                    if e.detail == 1 && e.event_x >= 0 && e.event_y >= 0 {
                        state
                            .target_presses
                            .push((e.event_x as u16, e.event_y as u16));
                    }
                    true
                }
                Event::KeyPress(e) => e.event == self.target,
                Event::MotionNotify(e) => e.event == self.target,
                Event::FocusOut(e) => e.event == self.target,
                Event::UnmapNotify(e) => e.window == self.bar || e.window == self.target,
                Event::DestroyNotify(e) => e.window == self.bar || e.window == self.target,
                Event::ConfigureNotify(e) => e.window == self.bar || e.window == self.target,
                Event::ReparentNotify(e) => e.window == self.bar || e.window == self.target,
                _ => false,
            };
            if interrupt {
                state.interrupted = true;
                self.stop.revoke();
            }
        }
        Ok(())
    }
}

#[cfg(test)]
#[path = "control_tests.rs"]
mod tests;
