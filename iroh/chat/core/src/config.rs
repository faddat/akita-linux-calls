// SPDX-License-Identifier: GPL-2.0-only
use std::{
    fs::{self, OpenOptions},
    io::{ErrorKind, Read, Write},
    net::{Ipv4Addr, SocketAddrV4},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path,
};

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use iroh::{EndpointId, RelayMode, RelayUrl, SecretKey};
use serde::Deserialize;
use zeroize::Zeroizing;

use crate::Result;

pub const MAX_JSON: usize = 32768;
pub const MAX_TEXT: usize = 4096;

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Command {
    Start(Start),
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
    #[cfg(feature = "voice")]
    #[serde(untagged)]
    Voice(crate::voice::Request),
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
pub enum Start {
    Local {
        dir: String,
        bind: Ipv4Addr,
        port: u16,
        #[cfg(feature = "voice")]
        #[serde(default)]
        voice: bool,
    },
    Relay {
        dir: String,
        profile: Internet,
        #[cfg(feature = "voice")]
        #[serde(default)]
        relay_voice: bool,
    },
}

#[cfg(feature = "voice")]
impl Start {
    pub(crate) fn codec(&self) -> Option<crate::voice::Codec> {
        use crate::voice::Codec;
        match self {
            Self::Local { voice: true, .. } => Some(Codec::Pcm),
            Self::Relay {
                relay_voice: true, ..
            } => Some(Codec::Adpcm),
            _ => None,
        }
    }
}

#[derive(Deserialize)]
pub enum Internet {
    #[serde(rename = "relay")]
    Relay,
    #[serde(rename = "peer")]
    Peer,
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
            #[cfg(feature = "voice")]
            Self::Voice(req) => req.check()?,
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
    pub route: Route,
    pub token: [u8; 16],
}

#[derive(Debug, PartialEq)]
pub enum Route {
    Direct(SocketAddrV4),
    Relay(RelayUrl),
    Peer(RelayUrl),
}

impl Invite {
    pub fn encode(&self) -> String {
        let mut bytes = self.id.as_bytes().to_vec();
        let prefix = match &self.route {
            Route::Direct(addr) => {
                bytes.extend_from_slice(&addr.ip().octets());
                bytes.extend_from_slice(&addr.port().to_be_bytes());
                bytes.extend_from_slice(&self.token);
                "mm1."
            }
            Route::Relay(url) | Route::Peer(url) => {
                bytes.extend_from_slice(&self.token);
                bytes.extend_from_slice(url.as_str().as_bytes());
                if matches!(self.route, Route::Peer(_)) {
                    "mmp1."
                } else {
                    "mmr1."
                }
            }
        };
        format!("{prefix}{}", URL_SAFE_NO_PAD.encode(bytes))
    }

    pub fn parse(raw: &str, local: &Self) -> Result<Self> {
        let value = raw.trim();
        if value.len() > 256 {
            return Err("invalid_invite");
        }
        let (prefix, rest) = value.split_once('.').ok_or("invalid_invite")?;
        let bytes = URL_SAFE_NO_PAD.decode(rest).map_err(|_| "invalid_invite")?;
        let (route, offset) = match (&local.route, prefix) {
            (Route::Direct(local), "mm1") if bytes.len() == 54 => {
                let ip = Ipv4Addr::new(bytes[32], bytes[33], bytes[34], bytes[35]);
                let port = u16::from_be_bytes([bytes[36], bytes[37]]);
                if !allowed(ip) || ip.is_loopback() != local.ip().is_loopback() || port == 0 {
                    return Err("invalid_invite");
                }
                (Route::Direct(SocketAddrV4::new(ip, port)), 38)
            }
            (Route::Relay(_), "mmr1") | (Route::Peer(_), "mmp1") if bytes.len() > 48 => {
                // Only use a URL from this build's production relay map.
                // Invite text never supplies an arbitrary server to dial.
                let url = RelayMode::Default
                    .relay_map()
                    .urls::<Vec<_>>()
                    .into_iter()
                    .find(|url| url.as_str().as_bytes() == &bytes[48..])
                    .ok_or("invalid_invite")?;
                (
                    if prefix == "mmp1" {
                        Route::Peer(url)
                    } else {
                        Route::Relay(url)
                    },
                    32,
                )
            }
            _ => return Err("invalid_invite"),
        };
        let id = EndpointId::from_bytes(bytes.first_chunk::<32>().ok_or("invalid_invite")?)
            .map_err(|_| "invalid_invite")?;
        if id == local.id {
            return Err("self_peer");
        }
        let mut token = [0u8; 16];
        token.copy_from_slice(&bytes[offset..offset + 16]);
        Ok(Self { id, route, token })
    }
}

pub fn identity(dir: &str, relay: bool) -> Result<SecretKey> {
    let path = Path::new(dir);
    // SAFETY: geteuid has no preconditions.
    let uid = unsafe { libc::geteuid() };
    let meta = fs::symlink_metadata(path).map_err(|_| "identity_failed")?;
    if !path.is_absolute() || !meta.is_dir() || meta.uid() != uid || meta.mode() & 0o7777 != 0o700 {
        return Err("identity_failed");
    }
    let key = path.join(if relay { "relay-identity" } else { "identity" });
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
            route: Route::Direct(SocketAddrV4::new(ip.into(), port)),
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
            assert_eq!(peer.route, copy.route);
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
    fn start_profiles_are_disjoint_and_explicit() {
        for data in [
            r#"{"type":"start","dir":"/private/test","bind":"10.1.0.2","port":0}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer"}"#,
        ] {
            assert!(matches!(
                Command::parse(data.as_bytes()),
                Ok(Command::Start(_))
            ));
        }
        for data in [
            r#"{"type":"start","dir":"/private/test"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"direct"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","bind":"127.0.0.1","port":0}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","voice":true}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","profile":"relay"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","relay_voice":1}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","url":"https://example.org"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","bind":"127.0.0.1"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","port":0}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","voice":true}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","voice":false}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","relay_voice":1}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","relay_voice":null}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","relay_voice":true,"relay_voice":true}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","relay_voice":true,"voice":true}"#,
            r#"{"type":"start","dir":"/private/test","bind":"127.0.0.1","port":0,"relay_voice":true}"#,
            r#"{"type":"start","dir":"/private/test","bind":"127.0.0.1","port":0,"relay_voice":false}"#,
            r#"{"type":"start","dir":"/private/test","bind":"127.0.0.1","port":0,"voice":1}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","profile":"relay"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","url":"https://example.org"}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","bind":"10.1.0.2","port":0}"#,
        ] {
            assert!(Command::parse(data.as_bytes()).is_err());
        }
    }

    #[test]
    fn voice_options_require_a_voice_build() {
        for data in [
            r#"{"type":"start","dir":"/private/test","bind":"127.0.0.1","port":0,"voice":true}"#,
            r#"{"type":"start","dir":"/private/test","bind":"127.0.0.1","port":0,"voice":false}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","relay_voice":true}"#,
            r#"{"type":"start","dir":"/private/test","profile":"relay","relay_voice":false}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","relay_voice":true}"#,
            r#"{"type":"start","dir":"/private/test","profile":"peer","relay_voice":false}"#,
            r#"{"type":"voice_call","session":"0123456789abcdef"}"#,
        ] {
            assert_eq!(
                Command::parse(data.as_bytes()).is_ok(),
                cfg!(feature = "voice")
            );
        }
    }

    #[cfg(feature = "voice")]
    #[test]
    fn each_profile_requires_its_own_explicit_voice_opt_in() {
        use crate::voice::Codec;
        use serde_json::json;

        for (mut data, flag, codec) in [
            (
                json!({"type":"start","dir":"test","bind":"127.0.0.1","port":0}),
                "voice",
                Codec::Pcm,
            ),
            (
                json!({"type":"start","dir":"test","profile":"relay"}),
                "relay_voice",
                Codec::Adpcm,
            ),
            (
                json!({"type":"start","dir":"test","profile":"peer"}),
                "relay_voice",
                Codec::Adpcm,
            ),
        ] {
            for enabled in [None, Some(false), Some(true)] {
                if let Some(value) = enabled {
                    data[flag] = value.into();
                }
                let Command::Start(start) = Command::parse(data.to_string().as_bytes()).unwrap()
                else {
                    panic!("expected start")
                };
                assert_eq!(start.codec(), enabled.unwrap_or_default().then_some(codec));
            }
        }
    }

    #[test]
    fn relay_roundtrip_is_pinned_and_cannot_cross_modes() {
        let lan = test_invite([10, 1, 0, 2], 2010);
        let urls = RelayMode::Default.relay_map().urls::<Vec<_>>();
        assert!(!urls.is_empty());
        for url in urls {
            let local = Invite {
                id: SecretKey::generate().public(),
                route: Route::Relay(url.clone()),
                token: [5; 16],
            };
            let peer = Invite {
                id: SecretKey::generate().public(),
                route: Route::Relay(url.clone()),
                token: [6; 16],
            };
            let wire = peer.encode();
            assert!(wire.starts_with("mmr1.") && wire.len() <= 256);
            let parsed = Invite::parse(&wire, &local).unwrap();
            assert_eq!(parsed.route, peer.route);
            assert_eq!(parsed.id, peer.id);
            assert_eq!(parsed.token, peer.token);
            assert_eq!(Invite::parse(&wire, &peer).err(), Some("self_peer"));
            assert!(Invite::parse(&lan.encode(), &local).is_err());
            assert!(Invite::parse(&wire, &lan).is_err());
            let peer_mode = Invite {
                id: local.id,
                route: Route::Peer(url.clone()),
                token: [7; 16],
            };
            let candidate = wire.replacen("mmr1.", "mmp1.", 1);
            assert!(Invite::parse(&candidate, &lan).is_err());
            assert!(Invite::parse(&candidate, &local).is_err());
            assert!(Invite::parse(&wire, &peer_mode).is_err());
            assert!(Invite::parse(&lan.encode(), &peer_mode).is_err());
            let fresh = Invite::parse(&candidate, &peer_mode).unwrap();
            assert_eq!(fresh.encode(), candidate);
            assert_eq!(fresh.route, Route::Peer(url.clone()));
            assert_eq!(fresh.id, peer.id);
            assert_eq!(fresh.token, peer.token);
            for suffix in [
                "",
                "http://127.0.0.1/",
                "https://example.org/",
                &format!("{}?query", url.as_str()),
                &format!("{}extra", url.as_str()),
            ] {
                let mut raw = peer.id.as_bytes().to_vec();
                raw.extend_from_slice(&peer.token);
                raw.extend_from_slice(suffix.as_bytes());
                let candidate = format!("mmr1.{}", URL_SAFE_NO_PAD.encode(&raw));
                assert!(Invite::parse(&candidate, &local).is_err());
            }
            for n in 0..wire.len() {
                assert!(Invite::parse(&wire[..n], &local).is_err());
            }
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
