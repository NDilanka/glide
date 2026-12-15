//! Window-directed keyboard and wheel delivery to a disposable fixture form.
use super::*;
use crate::demo::SURFACE;
use glide_core::{Access, Actor, Capture, Click, Denied, Point, Supervisor, Surface};
use x11rb::protocol::xproto::{
    ButtonPressEvent, ButtonReleaseEvent, KEY_PRESS_EVENT, KEY_RELEASE_EVENT, KeyPressEvent,
    KeyReleaseEvent,
};

const TEXT: Rectangle = Rectangle {
    x: 32,
    y: 60,
    width: 576,
    height: 52,
};
const LIST: Rectangle = Rectangle {
    x: 32,
    y: 156,
    width: 576,
    height: 222,
};
const GREEN: u32 = 0x155342;
const NAVY: u32 = 0x244c70;
const WAIT: Duration = Duration::from_secs(5);

#[derive(Clone, Copy, Debug)]
enum Edit {
    Letter(u8),
    Down,
    Up,
}

impl Edit {
    fn control(self) -> (Rectangle, u32) {
        match self {
            Self::Letter(_) => (TEXT, GREEN),
            Self::Down | Self::Up => (LIST, NAVY),
        }
    }
}

impl Actor for Edit {
    fn locate(&self, surface: Surface, rgb: &[u8]) -> Option<Point> {
        let (bounds, color) = self.control();
        let p = Point {
            x: bounds.x as u16 + 5,
            y: bounds.y as u16 + 5,
        };
        let offset = usize::from(p.y) * surface.stride + usize::from(p.x) * 3;
        (rgb.get(offset..offset + 3)? == &color.to_be_bytes()[1..]).then_some(p)
    }
}

struct Pending {
    target: Click,
    edit: Edit,
}

struct Form {
    fixture: Fixture,
    guard: Supervisor,
    mode: Mode,
    text: String,
    row: u8,
    // Unmodified lower-case letters in the disposable server's actual keymap.
    letters: Vec<(u8, u8)>,
}

impl Form {
    fn new(mode: Mode) -> Result<Self> {
        let mut guard = Supervisor::new(SURFACE.window, WAIT);
        guard.resume_locally();
        let fixture = Fixture::open(Some(guard.stop_handle()), true)?;
        let setup = fixture.conn.setup();
        let count = setup.max_keycode - setup.min_keycode + 1;
        let map = fixture
            .conn
            .get_keyboard_mapping(setup.min_keycode, count)?
            .reply()?;
        ensure!(map.keysyms_per_keycode > 0, "empty keymap");
        let letters = map
            .keysyms
            .chunks_exact(usize::from(map.keysyms_per_keycode))
            .enumerate()
            .filter_map(|(index, symbols)| {
                let letter = u8::try_from(symbols[0]).ok()?;
                letter
                    .is_ascii_lowercase()
                    .then_some((letter, setup.min_keycode + index as u8))
            })
            .collect();
        let form = Self {
            fixture,
            guard,
            mode,
            text: String::new(),
            row: 0,
            letters,
        };
        form.paint()?;
        Ok(form)
    }

    fn paint(&self) -> Result<()> {
        let f = &self.fixture;
        for (rect, color, label) in [
            (TEXT, GREEN, format!("Text: {}", self.text)),
            (LIST, NAVY, "Directory".to_owned()),
        ] {
            f.conn
                .change_gc(f.gc, &ChangeGCAux::new().foreground(color))?
                .check()?;
            f.conn
                .poly_fill_rectangle(f.window, f.gc, &[rect])?
                .check()?;
            f.conn
                .change_gc(
                    f.gc,
                    &ChangeGCAux::new().foreground(0xffffff).background(color),
                )?
                .check()?;
            f.conn
                .image_text8(f.window, f.gc, rect.x + 16, rect.y + 28, label.as_bytes())?
                .check()?;
        }
        for index in 0..5 {
            let label = format!("Entry {:02}", self.row + index + 1);
            f.conn
                .image_text8(
                    f.window,
                    f.gc,
                    LIST.x + 16,
                    LIST.y + 58 + i16::from(index) * 28,
                    label.as_bytes(),
                )?
                .check()?;
        }
        Ok(())
    }

    fn prepare(&mut self, edit: Edit) -> Result<Pending> {
        if let Edit::Letter(letter) = edit {
            ensure!(
                self.text.len() < 32 && self.letters.iter().any(|&(symbol, _)| symbol == letter),
                "fixture accepts up to 32 unmodified lowercase ASCII letters"
            );
        }
        let observed = self.guard.observe(|| crate::demo::capture(&self.fixture))?;
        let target = observed
            .propose(&edit)
            .context("form control missing or stopped")?;
        Ok(Pending { target, edit })
    }

    fn commit(&mut self, pending: Pending) -> Result<()> {
        let f = &self.fixture;
        let _operation = f.lock()?;
        let grab = ServerGrab::new(&f.conn)?;
        let detail = match pending.edit {
            Edit::Letter(letter) => {
                self.letters
                    .iter()
                    .find(|&&(symbol, _)| symbol == letter)
                    .context("unmapped key")?
                    .1
            }
            Edit::Down => 5,
            Edit::Up => 4,
        };
        self.guard.commit(
            pending.target,
            || {
                let captured_at = Instant::now();
                let rgb = f.capture_locked().map_err(|_| Denied::BackendLost)?;
                Ok(Capture {
                    surface: SURFACE,
                    access: Access::Allowed,
                    captured_at,
                    rgb,
                })
            },
            |point| {
                if self.mode == Mode::Execute {
                    send_pair(f, pending.edit, detail, point).map_err(|_| Denied::BackendLost)?;
                }
                Ok(())
            },
        )?;
        grab.release()
    }

    // The application reads its own X connection and derives effects from
    // received events. No proposed key, direction, or planned point is used here.
    fn receive(&mut self) -> Result<usize> {
        let f = &self.fixture;
        let editor = f.editor.as_ref().context("missing form owner")?;
        editor.get_input_focus()?.reply()?;
        let mut applied = 0;
        let mut pressed = None;
        while let Some(event) = editor.poll_for_event()? {
            let (press, key, detail, target, x, y) = match event {
                Event::KeyPress(e) => (true, true, e.detail, e.event, e.event_x, e.event_y),
                Event::KeyRelease(e) => (false, true, e.detail, e.event, e.event_x, e.event_y),
                Event::ButtonPress(e) => (true, false, e.detail, e.event, e.event_x, e.event_y),
                Event::ButtonRelease(e) => (false, false, e.detail, e.event, e.event_x, e.event_y),
                _ => continue,
            };
            ensure!(
                target == f.window && contains(if key { TEXT } else { LIST }, x, y),
                "form event outside intended control"
            );
            let identity = (key, detail, x, y);
            if press {
                ensure!(
                    pressed.replace(identity).is_none(),
                    "incomplete form event pair"
                );
                continue;
            }
            ensure!(pressed.take() == Some(identity), "unmatched form release");
            if key {
                let keymap = editor.get_keyboard_mapping(detail, 1)?.reply()?;
                let symbol = *keymap.keysyms.first().context("empty form keymap")?;
                let letter = u8::try_from(symbol)?;
                ensure!(
                    letter.is_ascii_lowercase() && self.text.len() < 32,
                    "unsupported form input"
                );
                self.text.push(char::from(letter));
            } else {
                self.row = match detail {
                    4 => self.row.saturating_sub(1),
                    5 => (self.row + 1).min(20),
                    _ => bail!("unsupported form wheel button"),
                };
            }
            applied += 1;
        }
        ensure!(pressed.is_none(), "incomplete form event pair");
        if applied > 0 {
            self.paint()?;
        }
        Ok(applied)
    }
}

fn contains(rect: Rectangle, x: i16, y: i16) -> bool {
    (rect.x..rect.x + rect.width as i16).contains(&x)
        && (rect.y..rect.y + rect.height as i16).contains(&y)
}

fn send_pair(f: &Fixture, edit: Edit, detail: u8, point: Point) -> Result<()> {
    let x = i16::try_from(point.x)?;
    let y = i16::try_from(point.y)?;
    ensure!(contains(edit.control().0, x, y), "outside form control");
    // NoEventMask routes only to the client that created this exact window.
    // No modifiers, global keyboard state, pointer warp, or pointer focus are used.
    let event = KeyPressEvent {
        response_type: KEY_PRESS_EVENT,
        detail,
        sequence: 0,
        time: CURRENT_TIME,
        root: f.root,
        event: f.window,
        child: NONE,
        root_x: x,
        root_y: y,
        event_x: x,
        event_y: y,
        state: Default::default(),
        same_screen: true,
    };
    if let Edit::Letter(letter) = edit {
        let keymap = f.conn.get_keyboard_mapping(detail, 1)?.reply()?;
        ensure!(
            keymap.keysyms.first() == Some(&u32::from(letter)),
            "keymap changed"
        );
        f.conn
            .send_event(false, f.window, EventMask::NO_EVENT, event)?
            .check()?;
        f.conn
            .send_event(
                false,
                f.window,
                EventMask::NO_EVENT,
                KeyReleaseEvent {
                    response_type: KEY_RELEASE_EVENT,
                    ..event
                },
            )?
            .check()?;
    } else {
        let press = ButtonPressEvent {
            response_type: BUTTON_PRESS_EVENT,
            detail,
            sequence: 0,
            time: CURRENT_TIME,
            root: f.root,
            event: f.window,
            child: NONE,
            root_x: x,
            root_y: y,
            event_x: x,
            event_y: y,
            state: Default::default(),
            same_screen: true,
        };
        f.conn
            .send_event(false, f.window, EventMask::NO_EVENT, press)?
            .check()?;
        f.conn
            .send_event(
                false,
                f.window,
                EventMask::NO_EVENT,
                ButtonReleaseEvent {
                    response_type: BUTTON_RELEASE_EVENT,
                    ..press
                },
            )?
            .check()?;
    }
    Ok(())
}

pub(crate) fn run(mode: Mode) -> Result<()> {
    let mut form = Form::new(mode)?;
    for edit in [
        Edit::Letter(b'g'),
        Edit::Letter(b'o'),
        Edit::Down,
        Edit::Down,
        Edit::Up,
    ] {
        let pending = form.prepare(edit)?;
        form.commit(pending)?;
        ensure!(
            form.receive()? == usize::from(mode == Mode::Execute),
            "unexpected form delivery"
        );
    }
    let expected = if mode == Mode::Execute {
        ("go", 1)
    } else {
        ("", 0)
    };
    ensure!((form.text.as_str(), form.row) == expected);
    println!(
        "{mode:?} · form text {:?} · first visible row {}",
        form.text,
        form.row + 1
    );
    Ok(())
}

#[cfg(test)]
#[path = "form_tests.rs"]
mod tests;
