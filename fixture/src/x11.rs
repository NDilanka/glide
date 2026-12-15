use std::fs::{self, File, Metadata};
use std::io::{Read, Write};
use std::os::unix::fs::{FileExt, FileTypeExt, MetadataExt, OpenOptionsExt};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail, ensure};
use glide_core::{Stop, provider::Mode};

mod controls;
pub(crate) mod form;
use controls::{BAR_HEIGHT, ControlBar};
use tempfile::{TempDir, tempfile_in};
use x11rb::connection::Connection;
use x11rb::protocol::Event;
use x11rb::protocol::xproto::{
    BUTTON_PRESS_EVENT, BUTTON_RELEASE_EVENT, ChangeGCAux, ConnectionExt as _, CreateGCAux,
    CreateWindowAux, EventMask, Gcontext, ImageFormat, ImageOrder, InputFocus, MOTION_NOTIFY_EVENT,
    MapState, Rectangle, VisualClass, Window, WindowClass,
};
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::rust_connection::{DefaultStream, RustConnection};
use x11rb::{CURRENT_TIME, NONE};

const WIDTH: u16 = 640;
const HEIGHT: u16 = 480;
const DEPTH: u8 = 24;
const BUTTON_SIZE: u16 = 40;
const BLACK: u32 = 0;
const BLUE: u32 = 0x0000ff;
const AUTH_PROTOCOL: &[u8] = b"MIT-MAGIC-COOKIE-1";
const START_TIMEOUT: Duration = Duration::from_secs(5);
const STOP_TIMEOUT: Duration = Duration::from_secs(2);
const POLL_INTERVAL: Duration = Duration::from_millis(10);

pub struct Fixture {
    controls: Option<ControlBar>,
    conn: Arc<RustConnection>,
    root: Window,
    window: Window,
    gc: Gcontext,
    bytes_per_pixel: usize,
    row_stride: usize,
    byte_order: ImageOrder,
    operations: Mutex<()>,
    editor: Option<RustConnection>,
    _server: Xvfb,
}

impl Fixture {
    pub fn for_session(mode: Mode, stop: Stop) -> Result<Self> {
        Self::open((mode == Mode::Preview).then_some(stop), false)
    }

    #[cfg(test)]
    pub fn start() -> Result<Self> {
        Self::open(None, false)
    }

    fn open(stop: Option<Stop>, editing: bool) -> Result<Self> {
        let screen_height = HEIGHT + if stop.is_some() { BAR_HEIGHT } else { 0 };
        let (server, connection) = Xvfb::start(screen_height)?;
        let editor = editing.then(|| server.connect()).transpose()?;
        let conn = Arc::new(connection);
        let setup = conn.setup();
        let screen = &setup.roots[0];
        ensure!(
            screen.width_in_pixels == WIDTH
                && screen.height_in_pixels == screen_height
                && screen.root_depth == DEPTH,
            "unexpected Xvfb screen geometry or depth"
        );
        let visual = screen
            .allowed_depths
            .iter()
            .filter(|depth| depth.depth == DEPTH)
            .flat_map(|depth| &depth.visuals)
            .find(|visual| visual.visual_id == screen.root_visual)
            .context("Xvfb root visual unavailable")?;
        ensure!(
            visual.class == VisualClass::TRUE_COLOR
                && visual.red_mask == 0xff0000
                && visual.green_mask == 0x00ff00
                && visual.blue_mask == 0x0000ff,
            "unexpected Xvfb root visual"
        );
        let format = setup
            .pixmap_formats
            .iter()
            .find(|format| format.depth == DEPTH)
            .context("Xvfb pixmap format unavailable")?;
        ensure!(
            matches!(format.bits_per_pixel, 24 | 32) && matches!(format.scanline_pad, 8 | 16 | 32),
            "unexpected Xvfb pixmap format"
        );
        let row_bits = usize::from(WIDTH) * usize::from(format.bits_per_pixel);
        let pad = usize::from(format.scanline_pad);
        let row_stride = row_bits.div_ceil(pad) * pad / 8;
        let byte_order = setup.image_byte_order;
        ensure!(
            matches!(byte_order, ImageOrder::LSB_FIRST | ImageOrder::MSB_FIRST),
            "unexpected Xvfb image byte order"
        );
        if stop.is_none() {
            conn.xtest_get_version(2, 2)?.reply()?;
        }

        let root = screen.root;
        let owner = editor.as_ref().unwrap_or(&conn);
        let window = owner.generate_id()?;
        let gc = conn.generate_id()?;
        owner
            .create_window(
                DEPTH,
                window,
                root,
                0,
                0,
                WIDTH,
                HEIGHT,
                0,
                WindowClass::INPUT_OUTPUT,
                screen.root_visual,
                &CreateWindowAux::new()
                    .background_pixel(BLACK)
                    .override_redirect(1)
                    .event_mask(if editing {
                        EventMask::NO_EVENT
                    } else {
                        EventMask::BUTTON_PRESS
                    }),
            )?
            .check()?;
        conn.create_gc(gc, window, &CreateGCAux::new())?.check()?;
        conn.map_window(window)?.check()?;
        conn.set_input_focus(InputFocus::NONE, window, CURRENT_TIME)?
            .check()?;

        let controls = stop
            .map(|handle| ControlBar::start(conn.clone(), root, window, handle, editing))
            .transpose()?;
        Ok(Self {
            controls,
            bytes_per_pixel: usize::from(format.bits_per_pixel) / 8,
            row_stride,
            byte_order,
            conn,
            root,
            window,
            gc,
            operations: Mutex::new(()),
            editor,
            _server: server,
        })
    }

    pub fn draw(&self, x: u16, y: u16) -> Result<()> {
        ensure!(
            x <= WIDTH - BUTTON_SIZE && y <= HEIGHT - BUTTON_SIZE,
            "button would extend outside the fixture"
        );
        let _operation = self.lock()?;
        self.conn
            .change_gc(self.gc, &ChangeGCAux::new().foreground(BLACK))?
            .check()?;
        self.conn
            .poly_fill_rectangle(
                self.window,
                self.gc,
                &[Rectangle {
                    x: 0,
                    y: 0,
                    width: WIDTH,
                    height: HEIGHT,
                }],
            )?
            .check()?;
        self.conn
            .change_gc(self.gc, &ChangeGCAux::new().foreground(BLUE))?
            .check()?;
        self.conn
            .poly_fill_rectangle(
                self.window,
                self.gc,
                &[Rectangle {
                    x: x as i16,
                    y: y as i16,
                    width: BUTTON_SIZE,
                    height: BUTTON_SIZE,
                }],
            )?
            .check()?;
        Ok(())
    }

    pub fn capture(&self) -> Result<Vec<u8>> {
        let _operation = self.lock()?;
        let grab = ServerGrab::new(&self.conn)?;
        let rgb = self.capture_locked()?;
        grab.release()?;
        Ok(rgb)
    }

    // Caller owns the operation lock and an X server grab through this read.
    fn capture_locked(&self) -> Result<Vec<u8>> {
        let children = self.validate_window()?;
        let root_children = self.conn.query_tree(self.root)?.reply()?.children;
        ensure!(
            children.is_empty()
                && if let Some(bar) = &self.controls {
                    bar.validate(&self.conn)?;
                    root_children == [self.window, bar.window]
                } else {
                    root_children.last() == Some(&self.window)
                },
            "fixture is no longer the sole surface in its capture area"
        );
        let image = self
            .conn
            .get_image(
                ImageFormat::Z_PIXMAP,
                self.window,
                0,
                0,
                WIDTH,
                HEIGHT,
                u32::MAX,
            )?
            .reply()?;
        ensure!(
            image.depth == DEPTH && image.data.len() == self.row_stride * usize::from(HEIGHT),
            "unexpected fixture image layout"
        );
        let row_bytes = usize::from(WIDTH) * self.bytes_per_pixel;
        let mut rgb = Vec::with_capacity(usize::from(WIDTH) * usize::from(HEIGHT) * 3);
        for row in image.data.chunks_exact(self.row_stride) {
            for pixel in row[..row_bytes].chunks_exact(self.bytes_per_pixel) {
                match self.byte_order {
                    ImageOrder::LSB_FIRST => rgb.extend_from_slice(&[pixel[2], pixel[1], pixel[0]]),
                    _ => rgb.extend_from_slice(&pixel[self.bytes_per_pixel - 3..]),
                }
            }
        }
        Ok(rgb)
    }

    pub fn click(&self, x: u16, y: u16) -> Result<()> {
        ensure!(
            self.controls.is_none(),
            "native control preview disables input delivery"
        );
        ensure!(x < WIDTH && y < HEIGHT, "click lies outside the fixture");
        let _operation = self.lock()?;
        let grab = ServerGrab::new(&self.conn)?;
        self.validate_window()?;

        let (x, y) = (x as i16, y as i16);
        let target = self
            .conn
            .translate_coordinates(self.root, self.root, x, y)?
            .reply()?;
        let local = self
            .conn
            .translate_coordinates(self.root, self.window, x, y)?
            .reply()?;
        ensure!(
            target.same_screen
                && target.child == self.window
                && local.same_screen
                && local.child == NONE
                && (local.dst_x, local.dst_y) == (x, y),
            "click target is outside the allowlisted window"
        );
        self.conn
            .xtest_fake_input(MOTION_NOTIFY_EVENT, 0, CURRENT_TIME, self.root, x, y, 0)?
            .check()?;
        let press = self
            .conn
            .xtest_fake_input(BUTTON_PRESS_EVENT, 1, CURRENT_TIME, NONE, 0, 0, 0)?
            .check();
        let release = self
            .conn
            .xtest_fake_input(BUTTON_RELEASE_EVENT, 1, CURRENT_TIME, NONE, 0, 0, 0)?
            .check();
        press?;
        release?;
        grab.release()
    }

    pub fn presses(&self) -> Result<Vec<(u16, u16)>> {
        let _operation = self.lock()?;
        if let Some(bar) = &self.controls {
            return bar.take_presses();
        }
        self.conn.get_input_focus()?.reply()?;
        let mut presses = Vec::new();
        while let Some(event) = self.conn.poll_for_event()? {
            if let Event::ButtonPress(event) = event
                && event.event == self.window
                && event.root == self.root
                && event.detail == 1
                && event.same_screen
                && event.response_type == BUTTON_PRESS_EVENT
            {
                let x = u16::try_from(event.event_x).context("negative fixture press x")?;
                let y = u16::try_from(event.event_y).context("negative fixture press y")?;
                ensure!(x < WIDTH && y < HEIGHT, "press landed outside the fixture");
                presses.push((x, y));
            }
        }
        Ok(presses)
    }

    fn lock(&self) -> Result<MutexGuard<'_, ()>> {
        self.operations
            .lock()
            .map_err(|_| anyhow::anyhow!("fixture operation lock was poisoned"))
    }

    fn validate_window(&self) -> Result<Vec<Window>> {
        let focus = self.conn.get_input_focus()?.reply()?;
        ensure!(focus.focus == self.window, "fixture lost focus");
        let attributes = self.conn.get_window_attributes(self.window)?.reply()?;
        ensure!(
            attributes.map_state == MapState::VIEWABLE,
            "fixture is not viewable"
        );
        let screen = self.conn.get_geometry(self.root)?.reply()?;
        let geometry = self.conn.get_geometry(self.window)?.reply()?;
        let tree = self.conn.query_tree(self.window)?.reply()?;
        ensure!(
            (screen.width, screen.height)
                == (
                    WIDTH,
                    HEIGHT
                        + if self.controls.is_some() {
                            BAR_HEIGHT
                        } else {
                            0
                        }
                )
                && tree.parent == self.root
                && geometry.depth == DEPTH
                && geometry.border_width == 0
                && (geometry.x, geometry.y, geometry.width, geometry.height)
                    == (0, 0, WIDTH, HEIGHT),
            "fixture geometry changed"
        );
        Ok(tree.children)
    }
}

// Keep selection and input atomic with respect to other clients of the disposable server.
struct ServerGrab<'a> {
    conn: &'a RustConnection,
    active: bool,
}

impl<'a> ServerGrab<'a> {
    fn new(conn: &'a RustConnection) -> Result<Self> {
        conn.grab_server()?.check()?;
        Ok(Self { conn, active: true })
    }

    fn release(mut self) -> Result<()> {
        self.conn.ungrab_server()?.check()?;
        self.active = false;
        Ok(())
    }
}

impl Drop for ServerGrab<'_> {
    fn drop(&mut self) {
        if self.active {
            let _ = self.conn.ungrab_server();
            let _ = self.conn.flush();
        }
    }
}

// Xvfb -displayfd allocates from a shared socket namespace. Starting one
// fixture while another exits can remove the newly allocated socket. Keep
// the lease until *after* the previous server and socket have been dropped.
// Capture and inference within a fixture still run concurrently.
static DISPLAY_LEASE: Mutex<()> = Mutex::new(());

struct Xvfb {
    cookie: [u8; 16],
    child: Child,
    socket: Option<DisplaySocket>,
    _private_dir: TempDir,
    _lease: MutexGuard<'static, ()>,
}

struct DisplaySocket {
    path: PathBuf,
    identity: Metadata,
}

impl Drop for DisplaySocket {
    fn drop(&mut self) {
        // Xvfb normally unlinks this itself. Clean up after a forced exit only
        // while the original socket still occupies the path.
        if let Ok(current) = fs::symlink_metadata(&self.path)
            && current.file_type().is_socket()
            && (current.dev(), current.ino()) == (self.identity.dev(), self.identity.ino())
        {
            let _ = fs::remove_file(&self.path);
        }
    }
}

impl Xvfb {
    fn start(screen_height: u16) -> Result<(Self, RustConnection)> {
        let lease = DISPLAY_LEASE.lock().unwrap_or_else(|err| err.into_inner());
        let private_dir = tempfile::tempdir().context("create private Xvfb directory")?;
        let authority = private_dir.path().join("Xauthority");
        let mut cookie = [0u8; 16];
        File::open("/dev/urandom")?.read_exact(&mut cookie)?;
        let mut auth_file = File::options()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&authority)?;
        // Xauthority FamilyWild permits writing the record before Xvfb allocates a display.
        auth_file.write_all(&u16::MAX.to_be_bytes())?;
        for field in [&[][..], &[], AUTH_PROTOCOL, &cookie] {
            auth_file.write_all(&(field.len() as u16).to_be_bytes())?;
            auth_file.write_all(field)?;
        }
        drop(auth_file);

        let readiness = tempfile_in(private_dir.path())?;
        let stderr = tempfile_in(private_dir.path())?;
        let child = Command::new("Xvfb")
            .env_remove("DISPLAY")
            .env_remove("XAUTHORITY")
            .args(["-displayfd", "1", "-auth"])
            .arg(&authority)
            .args([
                "-screen",
                "0",
                &format!("{WIDTH}x{screen_height}x{DEPTH}"),
                "-nolisten",
                "tcp",
                "-nocursor",
                "-nopn",
                "-terminate",
                "-extension",
                "GLX",
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::from(readiness.try_clone()?))
            .stderr(Stdio::from(stderr.try_clone()?))
            .spawn()
            .context("start Xvfb for the CPU fixture")?;
        let mut server = Self {
            cookie,
            child,
            socket: None,
            _private_dir: private_dir,
            _lease: lease,
        };
        let mut display = Vec::new();
        let deadline = Instant::now() + START_TIMEOUT;
        loop {
            // Cloned descriptors share an offset with Xvfb, so use a positioned read.
            let mut bytes = [0u8; 8];
            let count = readiness.read_at(&mut bytes, display.len() as u64)?;
            display.extend_from_slice(&bytes[..count]);
            if display.ends_with(b"\n") {
                break;
            }
            ensure!(display.len() < bytes.len(), "invalid Xvfb display number");
            if let Some(status) = server.child.try_wait()? {
                let mut diagnostics = [0u8; 2048];
                let count = stderr.read_at(&mut diagnostics, 0).unwrap_or(0);
                let diagnostics = String::from_utf8_lossy(&diagnostics[..count]);
                bail!(
                    "Xvfb exited during startup with {status}: {}",
                    diagnostics.trim()
                );
            }
            ensure!(Instant::now() < deadline, "timed out waiting for Xvfb");
            thread::sleep(POLL_INTERVAL);
        }
        let number: u16 = std::str::from_utf8(&display[..display.len() - 1])?
            .parse()
            .context("invalid Xvfb display number")?;
        let path = PathBuf::from(format!("/tmp/.X11-unix/X{number}"));
        let identity = fs::symlink_metadata(&path).context("find the private Xvfb socket")?;
        ensure!(
            identity.file_type().is_socket(),
            "Xvfb path is not a socket"
        );
        ensure!(
            server.child.try_wait()?.is_none(),
            "Xvfb exited before connection"
        );
        server.socket = Some(DisplaySocket {
            path: path.clone(),
            identity,
        });
        let conn = server.connect()?;
        ensure!(
            server.child.try_wait()?.is_none(),
            "Xvfb exited during connection"
        );
        Ok((server, conn))
    }

    fn connect(&self) -> Result<RustConnection> {
        let stream = UnixStream::connect(
            &self
                .socket
                .as_ref()
                .context("private display not ready")?
                .path,
        )
        .context("connect to the private Xvfb socket")?;
        let (stream, _) = DefaultStream::from_unix_stream(stream)?;
        let conn = RustConnection::connect_to_stream_with_auth_info(
            stream,
            0,
            AUTH_PROTOCOL.to_vec(),
            self.cookie.to_vec(),
        )
        .context("authenticate to the private Xvfb")?;
        Ok(conn)
    }
}

impl Drop for Xvfb {
    fn drop(&mut self) {
        if matches!(self.child.try_wait(), Ok(Some(_))) {
            return;
        }

        // Ask the child to close its display socket before resorting to SIGKILL.
        // An unreaped child retains its PID. The check also rules out signal groups.
        if let Ok(pid) = i32::try_from(self.child.id())
            && pid > 1
        {
            unsafe extern "C" {
                fn kill(pid: i32, signal: i32) -> i32;
            }
            // SAFETY: pid identifies this Child, which we have not reaped.
            const SIGTERM: i32 = 15;
            let _ = unsafe { kill(pid, SIGTERM) };
        }
        let deadline = Instant::now() + STOP_TIMEOUT;
        while matches!(self.child.try_wait(), Ok(None)) && Instant::now() < deadline {
            thread::sleep(POLL_INTERVAL);
        }
        // kill and wait are scoped to this Child and harmless after it is reaped.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[cfg(test)]
// Directed test input crosses the X server, without moving a pointer, using
// XTEST, or sending input to whichever window happens to own focus.
fn test_press(fixture: &Fixture, window: Window) -> Result<()> {
    use x11rb::protocol::xproto::ButtonPressEvent;
    let root_y = if window == fixture.window {
        12
    } else {
        HEIGHT as i16 + 12
    };
    fixture
        .conn
        .send_event(
            false,
            window,
            EventMask::BUTTON_PRESS,
            ButtonPressEvent {
                response_type: BUTTON_PRESS_EVENT,
                detail: 1,
                sequence: 0,
                time: CURRENT_TIME,
                root: fixture.root,
                event: window,
                child: NONE,
                root_x: 24,
                root_y,
                event_x: 24,
                event_y: 12,
                state: Default::default(),
                same_screen: true,
            },
        )?
        .check()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use x11rb::protocol::xproto::ConfigureWindowAux;

    #[test]
    fn captures_and_clicks_a_moving_button() -> Result<()> {
        let fixture = Fixture::start()?;
        fixture.draw(1, 1)?;
        let rgb = fixture.capture()?;
        let pixel_at = |x: usize, y: usize| {
            let offset = (y * usize::from(WIDTH) + x) * 3;
            &rgb[offset..offset + 3]
        };
        assert_eq!(rgb.len(), usize::from(WIDTH) * usize::from(HEIGHT) * 3);
        assert_eq!(pixel_at(0, 1), [0, 0, 0]);
        assert_eq!(pixel_at(1, 1), [0, 0, 255]);
        assert_eq!(pixel_at(40, 40), [0, 0, 255]);
        assert_eq!(pixel_at(41, 40), [0, 0, 0]);
        fixture.draw(600, 440)?;
        let moved = fixture.capture()?;
        assert_ne!(rgb, moved);
        assert_eq!(&moved[moved.len() - 3..], &[0, 0, 255]);
        fixture.click(620, 460)?;
        assert_eq!(fixture.presses()?, [(620, 460)]);
        assert!(fixture.presses()?.is_empty());
        assert!(fixture.click(WIDTH, 0).is_err());
        assert!(fixture.draw(WIDTH, 0).is_err());
        Ok(())
    }

    #[test]
    fn denies_focus_geometry_and_window_changes() -> Result<()> {
        let fixture = Fixture::start()?;
        let conn = &fixture.conn;
        conn.set_input_focus(InputFocus::NONE, fixture.root, CURRENT_TIME)?
            .check()?;
        assert!(fixture.capture().is_err());
        assert!(fixture.click(20, 20).is_err());
        conn.set_input_focus(InputFocus::NONE, fixture.window, CURRENT_TIME)?
            .check()?;
        conn.configure_window(fixture.window, &ConfigureWindowAux::new().width(600))?
            .check()?;
        assert!(fixture.capture().is_err());
        assert!(fixture.click(20, 20).is_err());
        conn.configure_window(
            fixture.window,
            &ConfigureWindowAux::new().width(WIDTH as u32),
        )?
        .check()?;

        let overlay = conn.generate_id()?;
        conn.create_window(
            DEPTH,
            overlay,
            fixture.root,
            0,
            0,
            40,
            40,
            0,
            WindowClass::INPUT_OUTPUT,
            x11rb::COPY_FROM_PARENT,
            &CreateWindowAux::new(),
        )?
        .check()?;
        conn.map_window(overlay)?.check()?;
        assert!(fixture.capture().is_err());
        assert!(fixture.click(20, 20).is_err());
        assert!(fixture.presses()?.is_empty());
        conn.destroy_window(overlay)?.check()?;
        fixture.capture()?;
        fixture.click(20, 20)?;
        assert_eq!(fixture.presses()?, [(20, 20)]);
        Ok(())
    }

    #[test]
    fn refuses_unauthenticated_clients_and_cleans_up_on_exit() -> Result<()> {
        let fixture = Fixture::start()?;
        let socket = fixture._server.socket.as_ref().unwrap();
        let path = socket.path.clone();
        let identity = socket.identity.clone();
        let stream = UnixStream::connect(&path)?;
        let (stream, _) = DefaultStream::from_unix_stream(stream)?;
        assert!(RustConnection::connect_to_stream(stream, 0).is_err());
        let private_dir = fixture._server._private_dir.path().to_owned();
        drop(fixture);
        // A parallel fixture may already have allocated this display number.
        if let Ok(current) = fs::symlink_metadata(path) {
            assert_ne!(
                (current.dev(), current.ino()),
                (identity.dev(), identity.ino())
            );
        }
        assert!(!private_dir.exists());
        Ok(())
    }

    #[test]
    fn denies_input_and_cleans_up_after_server_failure() -> Result<()> {
        let mut fixture = Fixture::start()?;
        let socket = fixture._server.socket.as_ref().unwrap();
        let path = socket.path.clone();
        let identity = socket.identity.clone();
        fixture._server.child.kill()?;
        fixture._server.child.wait()?;
        assert!(fixture.capture().is_err());
        assert!(fixture.click(20, 20).is_err());
        drop(fixture);
        if let Ok(current) = fs::symlink_metadata(path) {
            assert_ne!(
                (current.dev(), current.ino()),
                (identity.dev(), identity.ino())
            );
        }
        Ok(())
    }
}
