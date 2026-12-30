// SPDX-License-Identifier: GPL-2.0-only
use std::{
    fs::{self, OpenOptions},
    io::{ErrorKind, Read, Write},
    net::{Ipv4Addr, SocketAddrV4},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path,
};

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use iroh::{EndpointId, SecretKey};
use serde::Deserialize;
use zeroize::Zeroizing;

use crate::Result;

pub const MAX_JSON: usize = 32768;
pub const MAX_TEXT: usize = 4096;

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Command {
    Start {
        dir: String,
        bind: Ipv4Addr,
        port: u16,
    },
    Connect {
        invite: String,
    },
    Accept {
        peer: String,
    },
    Decline {
        peer: String,
    },
    Send {
        tag: u32,
        text: String,
    },
    Disconnect {},
    Stop {},
}

impl Command {
    pub fn parse(bytes: &[u8]) -> Result<Self> {
        if bytes.len() > MAX_JSON {
            return Err("invalid_command");
        }
        let cmd: Self = serde_json::from_slice(bytes).map_err(|_| "invalid_command")?;
        match &cmd {
            Self::Send { tag, text } => {
                valid_tag(*tag)?;
                valid_text(text)?;
            }
            Self::Connect { invite } if invite.len() > 256 => return Err("invalid_invite"),
            _ => {}
        }
        Ok(cmd)
    }
}

pub fn valid_tag(tag: u32) -> Result<()> {
    if (1..=i32::MAX as u32).contains(&tag) {
        Ok(())
    } else {
        Err("invalid_tag")
    }
}

pub fn valid_text(text: &str) -> Result<()> {
    if text.len() > MAX_TEXT
        || text.trim().is_empty()
        || text
            .chars()
            .any(|c| c.is_control() && !matches!(c, '\n' | '\t'))
    {
        return Err("invalid_text");
    }
    Ok(())
}

pub fn allowed(ip: Ipv4Addr) -> bool {
    ip.is_private()
        || ip == Ipv4Addr::LOCALHOST
        || (ip.is_link_local() && (1..=254).contains(&ip.octets()[2]))
}

pub struct Invite {
    pub id: EndpointId,
    pub addr: SocketAddrV4,
    pub token: [u8; 16],
}

impl Invite {
    pub fn encode(&self) -> String {
        let mut bytes = [0u8; 54];
        bytes[..32].copy_from_slice(self.id.as_bytes());
        bytes[32..36].copy_from_slice(&self.addr.ip().octets());
        bytes[36..38].copy_from_slice(&self.addr.port().to_be_bytes());
        bytes[38..].copy_from_slice(&self.token);
        format!("mm1.{}", URL_SAFE_NO_PAD.encode(bytes))
    }

    pub fn parse(raw: &str, local: &Self) -> Result<Self> {
        let value = raw.trim().strip_prefix("mm1.").ok_or("invalid_invite")?;
        if value.len() != 72 {
            return Err("invalid_invite");
        }
        let mut bytes = [0u8; 54];
        if URL_SAFE_NO_PAD.decode_slice(value, &mut bytes).ok() != Some(bytes.len()) {
            return Err("invalid_invite");
        }
        let id = EndpointId::from_bytes(bytes.first_chunk::<32>().ok_or("invalid_invite")?)
            .map_err(|_| "invalid_invite")?;
        let ip = Ipv4Addr::new(bytes[32], bytes[33], bytes[34], bytes[35]);
        let port = u16::from_be_bytes([bytes[36], bytes[37]]);
        if !allowed(ip) || ip.is_loopback() != local.addr.ip().is_loopback() || port == 0 {
            return Err("invalid_invite");
        }
        if id == local.id {
            return Err("self_peer");
        }
        let mut token = [0u8; 16];
        token.copy_from_slice(&bytes[38..]);
        Ok(Self {
            id,
            addr: SocketAddrV4::new(ip, port),
            token,
        })
    }
}

pub fn identity(dir: &str) -> Result<SecretKey> {
    let path = Path::new(dir);
    // SAFETY: geteuid has no preconditions.
    let uid = unsafe { libc::geteuid() };
    let meta = fs::symlink_metadata(path).map_err(|_| "identity_failed")?;
    if !path.is_absolute() || !meta.is_dir() || meta.uid() != uid || meta.mode() & 0o7777 != 0o700 {
        return Err("identity_failed");
    }
    let key = path.join("identity");
    let options = libc::O_CLOEXEC | libc::O_NOFOLLOW | libc::O_NONBLOCK;
    match OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(options)
        .open(&key)
    {
        Ok(mut file) => {
            let secret = SecretKey::generate();
            let data = Zeroizing::new(secret.to_bytes());
            file.write_all(&data[..])
                .and_then(|_| file.sync_all())
                .map_err(|_| "identity_failed")?;
            Ok(secret)
        }
        Err(err) if err.kind() == ErrorKind::AlreadyExists => {
            let mut file = OpenOptions::new()
                .read(true)
                .custom_flags(options)
                .open(&key)
                .map_err(|_| "identity_failed")?;
            let meta = file.metadata().map_err(|_| "identity_failed")?;
            if !meta.is_file()
                || meta.uid() != uid
                || meta.mode() & 0o7777 != 0o600
                || meta.nlink() != 1
                || meta.len() != 32
            {
                return Err("identity_failed");
            }
            let mut data = Zeroizing::new([0u8; 32]);
            file.read_exact(&mut data[..])
                .map_err(|_| "identity_failed")?;
            Ok(SecretKey::from_bytes(&data))
        }
        Err(_) => Err("identity_failed"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_invite(ip: [u8; 4], port: u16) -> Invite {
        Invite {
            id: SecretKey::generate().public(),
            addr: SocketAddrV4::new(ip.into(), port),
            token: [51; 16],
        }
    }

    #[test]
    fn private_ip_and_invite_roundtrip() {
        let local = test_invite([10, 0, 0, 2], 3457);
        for ip in [
            [192, 168, 1, 2],
            [172, 31, 1, 4],
            [169, 254, 42, 1],
            [10, 77, 0, 1],
        ] {
            let peer = test_invite(ip, 58123);
            let copy = Invite::parse(&peer.encode(), &local).unwrap();
            assert_eq!(peer.id, copy.id);
            assert_eq!(peer.addr, copy.addr);
            assert_eq!(peer.token, copy.token);
        }
        assert_eq!(
            Invite::parse(&local.encode(), &local).err(),
            Some("self_peer")
        );
        for ip in [
            [127, 0, 0, 1],
            [224, 1, 1, 1],
            [8, 8, 8, 8],
            [0; 4],
            [169, 254, 255, 23],
        ] {
            let peer = test_invite(ip, 4380);
            assert!(Invite::parse(&peer.encode(), &local).is_err());
        }
        assert!(Invite::parse(&test_invite([10, 0, 0, 3], 0).encode(), &local).is_err());
        for s in ["", "mm1.", "mm2.hello", &"x".repeat(8000)] {
            assert!(Invite::parse(s, &local).is_err());
        }
    }

    #[test]
    fn message_validation() {
        assert!(valid_text(&"🎧".repeat(1024)).is_ok());
        assert!(valid_text(&"🎧".repeat(1025)).is_err());
        for bad in [" \t\n", "a\0b", "\u{7f}", "x\ry"] {
            assert!(valid_text(bad).is_err());
        }
        assert!(valid_text("សួស្តី\n\tManjaro").is_ok());
        assert!(valid_tag(0).is_err());
        assert!(valid_tag(2147483648).is_err());
        assert!(Command::parse(br#"{"type":"disconnect","text":"bad"}"#).is_err());
    }
}
