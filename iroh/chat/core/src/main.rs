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

fn main() -> ExitCode {
    std::panic::set_hook(Box::new(|_| eprintln!("mm-chat internal error")));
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
    let Ok((mut control, events)) = Controller::start(&first) else {
        println!("{{\"type\":\"error\",\"code\":\"invalid_start\"}}");
        return ExitCode::FAILURE;
    };
    drop(input);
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
    for event in events {
        if event == r#"{"type":"stopped"}"# {
            stopped = true;
        }
        if event.contains(r#""type":"ready""#) {
            ready = true;
        }
        if writeln!(out, "{event}").and_then(|_| out.flush()).is_err() {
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
