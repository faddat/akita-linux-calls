// SPDX-License-Identifier: GPL-2.0-only
//! A single foreground conversation shared by the C ABI and stdio clients.
mod config;
mod engine;
mod link;
mod peer;
#[cfg(target_vendor = "apple")]
mod qr;
mod relay;
#[cfg(feature = "voice")]
mod voice;

use std::{
    ffi::{CStr, CString, c_char},
    sync::Mutex,
    thread,
};
use tokio::sync::{mpsc as queue, oneshot};

use config::Command;
pub use config::MAX_JSON;
type Result<T> = std::result::Result<T, &'static str>;
const EVENT_CAPACITY: usize = 128;
const COMMAND_CAPACITY: usize = 64;

struct Event {
    data: String,
    expires: Option<tokio::time::Instant>,
}

impl Event {
    fn fresh(self) -> Option<String> {
        self.expires
            .is_none_or(|t| tokio::time::Instant::now() < t)
            .then_some(self.data)
    }
}

/// Discard expired voice frames at the last handoff as well as on ingress.
/// Control and chat events never expire.
pub struct Events(queue::Receiver<Event>);

impl Events {
    fn try_recv(&mut self) -> std::result::Result<String, queue::error::TryRecvError> {
        loop {
            if let Some(data) = self.0.try_recv()?.fresh() {
                return Ok(data);
            }
        }
    }

    pub fn blocking_recv(&mut self) -> Option<String> {
        loop {
            if let Some(data) = self.0.blocking_recv()?.fresh() {
                return Some(data);
            }
        }
    }
}

pub struct Controller {
    input: queue::Sender<Result<Command>>,
    #[cfg(feature = "voice")]
    calls: voice::Router,
    stop: Option<oneshot::Sender<()>>,
    worker: Option<thread::JoinHandle<()>>,
}

impl Controller {
    pub fn start(json: &[u8]) -> Result<(Self, Events)> {
        let config = Command::parse(json).map_err(|_| "invalid_start")?;
        if !matches!(config, Command::Start(_)) {
            return Err("invalid_start");
        }
        let (input, chat) = queue::channel(COMMAND_CAPACITY);
        #[cfg(feature = "voice")]
        let calls = voice::Router::default();
        let commands = engine::Commands {
            chat,
            transient: peer::Transient::default(),
            #[cfg(feature = "voice")]
            calls: calls.clone(),
        };
        let (output, events) = queue::channel(EVENT_CAPACITY);
        let (stop, shutdown) = oneshot::channel();
        let worker = thread::Builder::new()
            .name("mm-chat".into())
            .spawn(move || {
                let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    let runtime = tokio::runtime::Builder::new_current_thread()
                        .enable_all()
                        .build()
                        .map_err(|_| "bind_failed")?;
                    let out = runtime.block_on(engine::run(config, commands, &output, shutdown));
                    runtime.shutdown_timeout(std::time::Duration::from_millis(500));
                    out
                }))
                .unwrap_or(Err("internal_error"));
                if let Err(code) = result {
                    let _ = engine::error(&output, code);
                }
                let _ = output.try_send(Event {
                    data: r#"{"type":"stopped"}"#.to_owned(),
                    expires: None,
                });
            })
            .map_err(|_| "internal_error")?;
        Ok((
            Self {
                input,
                #[cfg(feature = "voice")]
                calls,
                stop: Some(stop),
                worker: Some(worker),
            },
            Events(events),
        ))
    }

    /// False means stop was requested. No logs contain IPC or peer data.
    pub fn submit(&mut self, json: &[u8]) -> Result<bool> {
        let cmd = Command::parse(json);
        if matches!(cmd, Ok(Command::Stop {})) {
            self.shutdown();
            return Ok(false);
        }
        // Call controls must reach the voice task even if a reliable chat
        // write or receipt is waiting for QUIC flow control.
        #[cfg(feature = "voice")]
        if let Ok(Command::Voice(request)) = cmd {
            self.calls.submit(request)?;
            return Ok(true);
        }
        self.input.try_send(cmd).map_err(|_| "busy")?;
        Ok(true)
    }

    pub fn shutdown(&mut self) {
        if let Some(stop) = self.stop.take() {
            let _ = stop.send(());
        }
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

impl Drop for Controller {
    fn drop(&mut self) {
        self.shutdown();
    }
}

struct App {
    control: Controller,
    events: Events,
    stopped: bool,
}

static APP: Mutex<Option<App>> = Mutex::new(None);

#[cfg(feature = "voice")]
#[unsafe(no_mangle)]
pub extern "C" fn mm_voice_version() -> i32 {
    1
}

/// # Safety
/// Input must point to an immutable NUL-terminated UTF-8 string valid for this call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mm_start(json: *const c_char) -> i32 {
    if json.is_null() {
        return 1;
    }
    // SAFETY: caller holds the buffer for the duration of this function.
    let bytes = unsafe { CStr::from_ptr(json) }.to_bytes();
    let Ok(mut app) = APP.lock() else { return 1 };
    if app.is_some() {
        return 1;
    }
    let Ok((control, events)) = Controller::start(bytes) else {
        return 1;
    };
    *app = Some(App {
        control,
        events,
        stopped: false,
    });
    0
}

/// # Safety
/// Same input contract as mm_start. Do not call during shutdown.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mm_command(json: *const c_char) -> i32 {
    if json.is_null() {
        return 1;
    }
    // SAFETY: caller holds the buffer for the duration of this function.
    let bytes = unsafe { CStr::from_ptr(json) }.to_bytes();
    let Ok(mut state) = APP.lock() else { return 1 };
    let Some(app) = state.as_mut() else { return 1 };
    i32::from(app.control.submit(bytes).is_err())
}

/// A returned string is owned by the caller until passed to mm_free.
#[unsafe(no_mangle)]
pub extern "C" fn mm_poll() -> *mut c_char {
    let Ok(mut state) = APP.lock() else {
        return std::ptr::null_mut();
    };
    let Some(app) = state.as_mut().filter(|app| !app.stopped) else {
        return std::ptr::null_mut();
    };
    const STOPPED: &str = r#"{"type":"stopped"}"#;
    let event = match app.events.try_recv() {
        Ok(event) => event,
        Err(queue::error::TryRecvError::Empty) => return std::ptr::null_mut(),
        // The queue may have been too full for the terminal event. A client
        // must still learn that the worker is gone and release its hardware.
        Err(queue::error::TryRecvError::Disconnected) => STOPPED.to_owned(),
    };
    app.stopped = event == STOPPED;
    CString::new(event).map_or(std::ptr::null_mut(), CString::into_raw)
}

/// # Safety
/// Only pass a non-null return of mm_poll or mm_qr_decode exactly once,
/// without modifying it, or a null pointer.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mm_free(event: *mut c_char) {
    if !event.is_null() {
        // SAFETY: both producers transfer ownership with CString::into_raw.
        drop(unsafe { CString::from_raw(event) });
    }
}

/// Stops the worker, closes the endpoint and discards queued messages.
#[unsafe(no_mangle)]
pub extern "C" fn mm_stop() {
    if let Ok(mut app) = APP.lock() {
        drop(app.take());
    }
}
