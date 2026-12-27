use std::{
    env,
    fs::{OpenOptions, Permissions},
    io::{Read, Write},
    net::SocketAddr,
    os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
};

use iroh::{EndpointAddr, EndpointId, RelayUrl, SecretKey};
use zeroize::Zeroizing;

use crate::Result;

pub(crate) enum Action {
    Keygen(PathBuf),
    Run {
        key: PathBuf,
        bind: SocketAddr,
        peer: EndpointAddr,
    },
}

pub(crate) fn arguments() -> Result<Action> {
    let mut args = env::args_os().skip(1);
    let action = args.next().ok_or("bad_arguments")?;
    let mut key = None;
    let mut bind = None;
    let mut peer_id = None;
    let mut peer_addr = None;
    let mut relay = None;

    while let Some(flag) = args.next() {
        let value = args.next().ok_or("bad_arguments")?;
        if flag == "--key" && key.is_none() && !value.is_empty() {
            key = Some(PathBuf::from(value));
            continue;
        }
        let value = value.to_str().ok_or("bad_arguments")?;
        match flag.to_str() {
            Some("--bind") if bind.is_none() => {
                bind = Some(value.parse::<SocketAddr>().map_err(|_| "bad_bind")?);
            }
            Some("--peer-id") if peer_id.is_none() => {
                if value.len() != 64 || !value.bytes().all(|b| b.is_ascii_hexdigit()) {
                    return Err("bad_peer_id");
                }
                peer_id = Some(
                    value
                        .to_ascii_lowercase()
                        .parse::<EndpointId>()
                        .map_err(|_| "bad_peer_id")?,
                );
            }
            Some("--peer-addr") if peer_addr.is_none() => {
                let addr: SocketAddr = value.parse().map_err(|_| "bad_peer_addr")?;
                if addr.port() == 0 || addr.ip().is_unspecified() || addr.ip().is_multicast() {
                    return Err("bad_peer_addr");
                }
                peer_addr = Some(addr);
            }
            Some("--relay-url") if relay.is_none() => relay = Some(relay_url(value)?),
            _ => return Err("bad_arguments"),
        }
    }
    let key = key.ok_or("bad_arguments")?;
    if action == "keygen"
        && bind.is_none()
        && peer_id.is_none()
        && peer_addr.is_none()
        && relay.is_none()
    {
        return Ok(Action::Keygen(key));
    }
    if action != "run" || (peer_addr.is_none() && relay.is_none()) {
        return Err("bad_arguments");
    }
    let bind = bind.ok_or("bad_arguments")?;
    let mut peer = EndpointAddr::new(peer_id.ok_or("bad_arguments")?);
    if let Some(addr) = peer_addr {
        if addr.is_ipv4() != bind.is_ipv4() {
            return Err("bad_peer_addr");
        }
        peer = peer.with_ip_addr(addr);
    }
    if let Some(url) = relay {
        peer = peer.with_relay_url(url);
    }
    Ok(Action::Run { key, bind, peer })
}

fn relay_url(text: &str) -> Result<RelayUrl> {
    let url: RelayUrl = text.parse().map_err(|_| "bad_relay_url")?;
    if url.scheme() != "https"
        || url.host().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("bad_relay_url");
    }
    Ok(url)
}

pub(crate) fn keygen(path: &Path) -> Result<()> {
    let key = SecretKey::generate();
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)
        .map_err(|_| "key_create_failed")?;
    let bytes = Zeroizing::new(key.to_bytes());
    file.set_permissions(Permissions::from_mode(0o600))
        .and_then(|()| file.write_all(bytes.as_ref()))
        .and_then(|()| file.sync_all())
        .map_err(|_| "key_write_failed")?;
    writeln!(std::io::stdout().lock(), "{}", key.public()).map_err(|_| "stdout_failed")
}

pub(crate) fn load_key(path: &Path) -> Result<SecretKey> {
    // Check the already-open descriptor, avoiding a metadata/open race. O_NONBLOCK
    // keeps a mistaken FIFO path from stalling startup.
    let mut file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| "key_open_failed")?;
    let meta = file.metadata().map_err(|_| "key_read_failed")?;
    // SAFETY: geteuid takes no arguments and has no preconditions.
    let uid = unsafe { libc::geteuid() };
    if !meta.is_file()
        || meta.nlink() != 1
        || meta.uid() != uid
        || !matches!(meta.mode() & 0o7777, 0o400 | 0o600)
    {
        return Err("unsafe_key");
    }
    let mut bytes = Zeroizing::new([0; 32]);
    if meta.len() != 32 || file.read_exact(bytes.as_mut()).is_err() {
        return Err("bad_key");
    }
    Ok(SecretKey::from_bytes(&bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn relay_must_be_an_explicit_https_server() {
        assert!(relay_url("https://relay.example.invalid:443/").is_ok());
        for invalid in [
            "http://127.0.0.1",
            "https://name:password@relay.example.invalid",
            "https://relay.example.invalid/?extra",
            "localhost",
        ] {
            assert!(relay_url(invalid).is_err());
        }
    }
}
