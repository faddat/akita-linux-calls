//! The local controller supplies one bounded JSON command per line.
use std::io::{self, BufRead, Write};

use base64::{Engine, engine::general_purpose::STANDARD};
use serde::{Deserialize, Serialize};
use tokio::sync::mpsc;

use crate::Result;

pub(crate) const MAX_AUDIO: usize = 512;
const MAX_LINE: usize = 1024;

// The index in this list plus one is the control byte on the reliable stream.
const TOKENS: [&str; 7] = [
    "call", "answer", "decline", "hangup", "busy", "ping", "pong",
];

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
enum Input {
    Connect {},
    Control { data: String },
    Audio { data: String },
    Disconnect {},
    Quit {},
}

#[derive(Debug, PartialEq)]
pub(crate) enum Command {
    Connect,
    Control(u8),
    Audio(Vec<u8>),
    Disconnect,
    Quit,
}

impl Command {
    fn parse(line: &[u8]) -> Result<Self> {
        match serde_json::from_slice(line).map_err(|_| "bad_command")? {
            Input::Connect {} => Ok(Self::Connect),
            Input::Disconnect {} => Ok(Self::Disconnect),
            Input::Quit {} => Ok(Self::Quit),
            Input::Control { data } => TOKENS
                .iter()
                .position(|&token| token == data)
                .map(|i| Self::Control(i as u8 + 1))
                .ok_or("bad_control"),
            Input::Audio { data } => {
                let bytes = STANDARD.decode(data).map_err(|_| "bad_audio")?;
                if !(1..=MAX_AUDIO).contains(&bytes.len()) {
                    return Err("bad_audio");
                }
                Ok(Self::Audio(bytes))
            }
        }
    }
}

#[derive(Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub(crate) enum Event {
    Ready,
    Connected { incoming: bool },
    Control { data: &'static str },
    Audio { data: String },
    Disconnected,
    Error { data: &'static str },
}

impl Event {
    pub(crate) fn control(byte: u8) -> Result<Self> {
        TOKENS
            .get(byte.wrapping_sub(1) as usize)
            .map(|&data| Self::Control { data })
            .ok_or("session_failed")
    }

    pub(crate) fn audio(bytes: &[u8]) -> Self {
        Self::Audio {
            data: STANDARD.encode(bytes),
        }
    }

    pub(crate) fn emit(&self) -> Result<()> {
        let mut line = serde_json::to_vec(self).map_err(|_| "stdout_failed")?;
        line.push(b'\n');
        let mut out = io::stdout().lock();
        out.write_all(&line)
            .and_then(|()| out.flush())
            .map_err(|_| "stdout_failed")
    }
}

pub(crate) type Commands = mpsc::Receiver<Result<Command>>;

pub(crate) fn stdin() -> Commands {
    // Tokio's standard-input task cannot cancel an in-flight read at shutdown.
    // A dedicated reader lets "quit" work even while the parent keeps stdin open.
    let (tx, rx) = mpsc::channel(16);
    std::thread::spawn(move || {
        let mut input = io::stdin().lock();
        while let Ok(Some(command)) = next_command(&mut input) {
            if tx.blocking_send(command).is_err() {
                break;
            }
        }
    });
    rx
}

fn next_command(reader: &mut impl BufRead) -> io::Result<Option<Result<Command>>> {
    let mut line = Vec::new();
    loop {
        let buf = reader.fill_buf()?;
        if buf.is_empty() {
            return Ok((!line.is_empty()).then_some(Err("bad_command")));
        }
        let newline = buf.iter().position(|&b| b == b'\n');
        let n = newline.unwrap_or(buf.len());
        if line.len() + n > MAX_LINE {
            reader.skip_until(b'\n')?;
            return Ok(Some(Err("bad_command")));
        }
        line.extend_from_slice(&buf[..n]);
        reader.consume(n + usize::from(newline.is_some()));
        if newline.is_some() {
            return Ok(Some(Command::parse(&line)));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn command_schema_is_closed() {
        for input in [
            r#"{"type":"connect","peer":"other"}"#,
            r#"{"type":"quit","data":""}"#,
            r#"{"type":"control","data":"call\nhangup"}"#,
            r#"{"type":"audio","data":"?"}"#,
            r#"{"type":"audio","data":""}"#,
            r#"{"type":"control","data":"unknown"}"#,
        ] {
            assert!(Command::parse(input.as_bytes()).is_err(), "{input}");
        }
        for n in [1, MAX_AUDIO, MAX_AUDIO + 1] {
            let line = serde_json::to_vec(&Event::audio(&vec![0xff; n])).unwrap();
            assert_eq!(Command::parse(&line).is_ok(), n <= MAX_AUDIO);
        }
        for code in 0..=255 {
            let Ok(event) = Event::control(code) else {
                assert!(!(1..=7).contains(&code));
                continue;
            };
            let line = serde_json::to_vec(&event).unwrap();
            assert_eq!(Command::parse(&line), Ok(Command::Control(code)));
        }
    }

    #[test]
    fn oversize_line_does_not_consume_the_following_command() {
        let input = format!("{}\n{{\"type\":\"quit\"}}\n", "x".repeat(20000));
        let mut reader = io::BufReader::with_capacity(19, input.as_bytes());
        assert_eq!(next_command(&mut reader).unwrap(), Some(Err("bad_command")));
        assert_eq!(next_command(&mut reader).unwrap(), Some(Ok(Command::Quit)));
        assert_eq!(next_command(&mut reader).unwrap(), None);
    }
}
