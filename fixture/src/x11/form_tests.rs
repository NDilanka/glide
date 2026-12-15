use super::*;
use x11rb::protocol::xproto::ConfigureWindowAux;

#[test]
fn guarded_input_preview_and_execution_have_independent_readback() -> Result<()> {
    run(Mode::Preview)?;
    let mut form = Form::new(Mode::Execute)?;
    assert!(form.prepare(Edit::Letter(b'\n')).is_err());
    let original = form.fixture.capture()?;
    let pointer = form
        .fixture
        .conn
        .query_pointer(form.fixture.root)?
        .reply()?;
    let mut last = original.clone();
    for (edit, expected_text, expected_row) in [
        (Edit::Letter(b'g'), "g", 0),
        (Edit::Letter(b'o'), "go", 0),
        (Edit::Down, "go", 1),
        (Edit::Up, "go", 0),
    ] {
        let pending = form.prepare(edit)?;
        form.commit(pending)?;
        assert_eq!(form.receive()?, 1);
        assert_eq!(
            (form.text.as_str(), form.row),
            (expected_text, expected_row)
        );
        let now = form.fixture.capture()?;
        let changed = now
            .as_chunks::<3>()
            .0
            .iter()
            .zip(last.as_chunks::<3>().0)
            .enumerate()
            .filter(|(_, (before, after))| before != after)
            .map(|(i, _)| i)
            .collect::<Vec<_>>();
        assert!(!changed.is_empty());
        assert!(changed.iter().all(|&index| contains(
            edit.control().0,
            (index % 640) as i16,
            (index / 640) as i16
        )));
        last = now;
    }
    let after = form
        .fixture
        .conn
        .query_pointer(form.fixture.root)?
        .reply()?;
    assert_eq!(
        (after.root_x, after.root_y, after.mask),
        (pointer.root_x, pointer.root_y, pointer.mask)
    );
    Ok(())
}

#[test]
fn native_stop_denies_pending_key_and_wheel_without_delivery() -> Result<()> {
    for edit in [Edit::Letter(b'a'), Edit::Down] {
        let mut form = Form::new(Mode::Execute)?;
        let pending = form.prepare(edit)?;
        let bar = form.fixture.controls.as_ref().unwrap().window;
        test_press(&form.fixture, bar)?;
        assert!(form.commit(pending).is_err());
        assert!(form.prepare(edit).is_err());
        let editor = form.fixture.editor.as_ref().unwrap();
        editor.get_input_focus()?.reply()?;
        assert!(
            editor.poll_for_event()?.is_none(),
            "input reached the form after Stop"
        );
        assert_eq!((form.text.as_str(), form.row), ("", 0));
    }
    Ok(())
}

#[test]
fn changed_target_or_observation_denies_window_directed_input() -> Result<()> {
    for interrupt in [
        "stale pixels",
        "focus loss",
        "moved target",
        "takeover",
        "covered target",
    ] {
        let mut form = Form::new(Mode::Execute)?;
        let pending = form.prepare(Edit::Down)?;
        let f = &form.fixture;
        match interrupt {
            "stale pixels" => f.draw(0, 0)?,
            "focus loss" => f
                .conn
                .set_input_focus(InputFocus::NONE, f.root, CURRENT_TIME)?
                .check()?,
            "moved target" => f
                .conn
                .configure_window(f.window, &ConfigureWindowAux::new().x(1))?
                .check()?,
            "takeover" => test_press(f, f.window)?,
            _ => {
                let cover = f.conn.generate_id()?;
                f.conn
                    .create_window(
                        DEPTH,
                        cover,
                        f.root,
                        0,
                        0,
                        160,
                        240,
                        0,
                        WindowClass::INPUT_OUTPUT,
                        x11rb::COPY_FROM_PARENT,
                        &CreateWindowAux::new(),
                    )?
                    .check()?;
                f.conn.map_window(cover)?.check()?;
            }
        }
        assert!(form.commit(pending).is_err(), "{interrupt}");
        assert_eq!(form.receive()?, 0);
    }
    Ok(())
}
