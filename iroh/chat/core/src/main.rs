// SPDX-License-Identifier: GPL-2.0-only
use mm_chat::{Controller, MAX_JSON};
use std::{
    env,
    io::{self, BufRead, Read, Write},
    process::ExitCode,
    thread,
};

fn next(input: &mut impl BufRead) -> io::Result<Option<Vec<u8>>> {
    let mut line = Vec::new();
    let n = input
        .take((MAX_JSON + 2) as u64)
        .read_until(b'\n', &mut line)?;
    if n == 0 {
        return Ok(None);
    }
    if line.pop() != Some(b'\n') || line.len() > MAX_JSON {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(Some(line))
}

#[cfg(feature = "voice")]
mod output {
    use std::{
        os::fd::{AsRawFd, RawFd},
        sync::mpsc::{Receiver, SyncSender, sync_channel},
        thread,
        time::{Duration, Instant},
    };

    const LIMIT: Duration = Duration::from_secs(2);

    // Controller::start has validated the profile, field types and exclusions.
    // Both audio transports send identical PCM records over this local pipe.
    pub(super) fn enabled(first: &[u8]) -> bool {
        serde_json::from_slice::<serde_json::Value>(first)
            .is_ok_and(|start| start["voice"] == true || start["relay_voice"] == true)
    }

    // Each write sends its deadline, then its completion time. Waiting for
    // the first of the pair is unbounded: a silent or muted call is normal.
    fn healthy(rx: Receiver<Instant>) -> bool {
        while let Ok(deadline) = rx.recv() {
            let left = deadline.saturating_duration_since(Instant::now());
            if !matches!(rx.recv_timeout(left), Ok(done) if done < deadline) {
                return false;
            }
        }
        true
    }

    pub(super) fn watchdog() -> SyncSender<Instant> {
        let (tx, rx) = sync_channel(2);
        thread::spawn(move || {
            if !healthy(rx) {
                // POLLOUT cannot guarantee space for a whole line. Do not
                // run exit handlers or flush a blocked/partial stdout record.
                // SAFETY: terminate only this standalone helper process.
                unsafe { libc::_exit(1) }
            }
        });
        tx
    }

    fn writable(fd: RawFd, timeout_ms: i32) -> bool {
        let mut pfd = libc::pollfd {
            fd,
            events: libc::POLLOUT,
            revents: 0,
        };
        // SAFETY: pfd is a writable array of one descriptor for this call.
        let count = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
        count == 1 && pfd.revents == libc::POLLOUT
    }

    pub(super) fn ready(out: &impl AsRawFd) -> bool {
        writable(out.as_raw_fd(), LIMIT.as_millis() as i32)
    }

    pub(super) fn begin(tx: &SyncSender<Instant>) -> bool {
        tx.send(Instant::now() + LIMIT).is_ok()
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn protect_both_voice_profiles_but_leave_text_pipes_alone() {
            assert!(enabled(
                br#"{"type":"start","bind":"127.0.0.1","voice":true}"#
            ));
            assert!(enabled(
                br#"{"type":"start","profile":"relay","relay_voice":true}"#
            ));
            assert!(enabled(
                br#"{"type":"start","profile":"peer","relay_voice":true}"#
            ));
            assert!(!enabled(
                br#"{"type":"start","profile":"relay","relay_voice":false}"#
            ));
            assert!(!enabled(br#"{"type":"start","profile":"relay"}"#));
            assert!(!enabled(br#"{"type":"start","bind":"127.0.0.1"}"#));
        }

        #[test]
        fn idle_timely_and_stalled_writers() {
            let now = Instant::now();
            let (tx, rx) = sync_channel(2);
            drop(tx);
            assert!(healthy(rx));
            let (tx, rx) = sync_channel(2);
            tx.send(now + LIMIT).unwrap();
            tx.send(now).unwrap();
            drop(tx);
            assert!(healthy(rx));
            let (tx, rx) = sync_channel(2);
            tx.send(now).unwrap();
            assert!(!healthy(rx)); // No completion and the deadline has passed.
        }

        #[test]
        fn pipe_readiness_does_not_change_flags() {
            let (reader, writer) = std::io::pipe().unwrap();
            let fd = writer.as_raw_fd();
            // SAFETY: the writer owns the open descriptor for the whole test.
            let flags = || unsafe { libc::fcntl(fd, libc::F_GETFL) };
            let before = flags();
            assert!(before >= 0 && writable(fd, 0));
            assert_eq!(flags(), before);
            drop(reader);
            assert!(!writable(fd, 0));
        }

        #[cfg(target_os = "linux")]
        #[test]
        fn paused_reader_with_a_full_pipe() {
            use std::io::{Read, Write};
            let (mut reader, mut writer) = std::io::pipe().unwrap();
            let fd = writer.as_raw_fd();
            // SAFETY: query the capacity of this test's private, empty pipe.
            let capacity = unsafe { libc::fcntl(fd, libc::F_GETPIPE_SZ) };
            assert!(capacity > 0);
            let mut bytes = vec![0; capacity as usize];
            writer.write_all(&bytes).unwrap();
            assert!(!writable(fd, 0));
            reader.read_exact(&mut bytes).unwrap();
            assert!(writable(fd, 0));
        }
    }
}

fn main() -> ExitCode {
    std::panic::set_hook(Box::new(|_| eprintln!("mm-chat internal error")));
    #[cfg(feature = "voice")]
    if env::args_os()
        .skip(1)
        .eq([std::ffi::OsString::from("--voice-version")])
    {
        println!("{}", mm_chat::mm_voice_version());
        return ExitCode::SUCCESS;
    }
    if !env::args_os()
        .skip(1)
        .eq([std::ffi::OsString::from("--stdio")])
    {
        eprintln!("Usage: mm-chat --stdio");
        return ExitCode::FAILURE;
    }
    let mut input = io::stdin().lock();
    let Ok(Some(first)) = next(&mut input) else {
        return ExitCode::FAILURE;
    };
    let Ok((mut control, mut events)) = Controller::start(&first) else {
        println!("{{\"type\":\"error\",\"code\":\"invalid_start\"}}");
        return ExitCode::FAILURE;
    };
    drop(input);
    #[cfg(feature = "voice")]
    let watch = output::enabled(&first).then(output::watchdog);
    thread::spawn(move || {
        let mut stdin = io::stdin().lock();
        while let Ok(Some(bytes)) = next(&mut stdin) {
            if !matches!(control.submit(&bytes), Ok(true)) {
                break;
            }
        }
    });
    let mut out = io::stdout().lock();
    let mut ready = false;
    let mut stopped = false;
    while let Some(event) = events.blocking_recv() {
        if event == r#"{"type":"stopped"}"# {
            stopped = true;
        }
        if event.contains(r#""type":"ready""#) {
            ready = true;
        }
        #[cfg(feature = "voice")]
        if watch.as_ref().is_some_and(|tx| !output::begin(tx)) {
            return ExitCode::FAILURE;
        }
        let sent = writeln!(out, "{event}").and_then(|_| out.flush());
        #[cfg(feature = "voice")]
        if let Some(tx) = &watch {
            let _ = tx.send(std::time::Instant::now());
        }
        if sent.is_err() {
            return ExitCode::FAILURE;
        }
        // Wait before the next dequeue so Events expires speech while stdout
        // is full. The first record is the startup status and has no audio.
        #[cfg(feature = "voice")]
        if watch.is_some() && !stopped && !output::ready(&out) {
            return ExitCode::FAILURE;
        }
    }
    if stopped && ready {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_framing() {
        assert!(next(&mut &b"{}"[..]).is_err());
        assert!(next(&mut vec![0u8; MAX_JSON + 12].as_slice()).is_err());
        assert_eq!(next(&mut &b"{}\n"[..]).unwrap(), Some(b"{}".to_vec()));
    }
}
