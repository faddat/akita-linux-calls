// SPDX-License-Identifier: GPL-2.0-only
use std::{
    cell::Cell,
    collections::VecDeque,
    net::{SocketAddr, SocketAddrV4},
    time::Duration,
};

use iroh::{
    Endpoint, RelayMode, Watcher,
    dns::DnsResolver,
    endpoint::{NetReportConfig, PortmapperConfig, QuicTransportConfig, VarInt, presets},
};
use serde_json::json;
use tokio::{
    sync::mpsc::Receiver,
    task::JoinSet,
    time::{Instant, sleep, timeout},
};

#[cfg(feature = "voice")]
use crate::voice::Codec;
use crate::{
    Result,
    config::{self, Command, Internet, Invite, Route, Start},
    link::{self, Item, Link},
    peer, relay,
};
#[cfg(not(feature = "voice"))]
use std::convert::Infallible as Codec;

pub(crate) struct Commands {
    pub(crate) chat: Receiver<Result<Command>>,
    pub(crate) transient: peer::Transient,
    #[cfg(feature = "voice")]
    pub(crate) calls: crate::voice::Router,
}
pub(crate) type Output = tokio::sync::mpsc::Sender<crate::Event>;

pub(crate) fn emit(events: &Output, value: serde_json::Value) -> Result<()> {
    events
        .try_send(crate::Event {
            data: value.to_string(),
            expires: None,
        })
        .map_err(|_| "event_queue_full")
}

pub fn error(events: &Output, code: &'static str) -> Result<()> {
    emit(events, json!({"type":"error","code":code}))
}

fn check_idle(events: &Output, cmd: Result<Command>, connected: bool) -> Result<()> {
    let code = match cmd {
        Err(code) => code,
        Ok(Command::Connect { .. }) => "busy",
        Ok(Command::Send { .. }) if !connected => "not_connected",
        Ok(Command::Accept { .. } | Command::Decline { .. }) => "wrong_peer",
        #[cfg(feature = "voice")]
        Ok(Command::Voice(_)) => return Ok(()), // Late frame after a hangup.
        _ => "invalid_command",
    };
    error(events, code)
}

// Before accepting a request, authenticate the remote ID over QUIC, verify
// it knows this listener's fresh invite, then ask the user. No message
// bytes are accepted in this state. A reject is terminal for this stream.
async fn consent(
    ep: &Endpoint,
    link: &mut Link,
    inbound: bool,
    input: &mut Commands,
    events: &Output,
) -> Result<()> {
    let remote = link.conn.remote_id().to_string();
    if inbound {
        emit(events, json!({"type":"incoming","peer":remote}))?;
    }
    let deadline = sleep(Duration::from_secs(if inbound { 60 } else { 65 }));
    tokio::pin!(deadline);
    let mut byte = [0; 1];
    loop {
        tokio::select! {
            _ = &mut deadline => return Err("timeout"),
            other = ep.accept() => other.ok_or("lost")?.refuse(),
            msg = link.rx.read(&mut byte) => {
                if !matches!(msg, Ok(Some(1))) { return Err("lost") }
                return match byte[0] {
                    link::ACCEPT if !inbound => Ok(()),
                    link::DECLINE if !inbound => Err("declined"),
                    link::END => Err("cancelled"),
                    _ => Err("protocol"),
                }
            }
            cmd = input.chat.recv() => match cmd.ok_or("cancelled")? {
                Ok(Command::Accept { peer }) if inbound && peer == remote =>
                    return link::write(&mut link.tx, &[link::ACCEPT]).await,
                Ok(Command::Decline { peer }) if inbound && peer == remote =>
                    return Err("declined"),
                Ok(Command::Disconnect {}) => return Err("cancelled"),
                other => check_idle(events, other, false)?,
            }
        }
    }
}

async fn chat(
    ep: &Endpoint,
    link: &mut Link,
    input: &mut Commands,
    events: &Output,
    inbound: bool,
    voice: Option<Codec>,
    accepted_id: Option<iroh::EndpointId>,
) -> Result<()> {
    let identity = accepted_id.unwrap_or_else(|| link.conn.remote_id());
    let peer = identity.to_string();
    emit(events, json!({"type":"connected","peer":peer}))?;
    let report =
        |route: &'static str| emit(events, json!({"type":"path","peer":peer,"route":route}));
    let mut route = "checking";
    if accepted_id.is_some() {
        route = peer::selected(&link.conn);
        report(route)?;
    }
    #[cfg(feature = "voice")]
    let _calls = voice
        .map(|codec| {
            input
                .calls
                .start(link.conn.clone(), identity, inbound, events.clone(), codec)
        })
        .transpose()?;
    #[cfg(not(feature = "voice"))]
    let _ = (inbound, voice);
    let mut waiting = VecDeque::new();
    let (mut last_tx, mut last_rx) = (0u32, 0u32);
    loop {
        // Keep exactly one receive future alive, even if a local send wins
        // the select while a remote message is being reassembled.
        let receive = link::read(&mut link.rx);
        tokio::pin!(receive);
        let item = loop {
            let oldest = waiting.front().map(|&(_, t)| t);
            tokio::select! {
                frame = &mut receive => break frame?,
                Some(changed) = peer::change(&link.conn, route), if accepted_id.is_some() => {
                    route = changed;
                    report(route)?;
                }
                more = ep.accept() => more.ok_or("lost")?.refuse(),
                _ = tokio::time::sleep_until(oldest.unwrap_or_else(Instant::now)), if oldest.is_some() =>
                    return Err("timeout"),
                cmd = input.chat.recv() => match cmd.ok_or("lost")? {
                    Ok(Command::Send { tag, text }) if tag > last_tx && waiting.len() < 32 => {
                        link::send(&mut link.tx, tag, &text).await?;
                        last_tx = tag;
                        waiting.push_back((tag, Instant::now() + Duration::from_secs(25)));
                    }
                    Ok(Command::Send { tag, .. }) =>
                        error(events, if tag <= last_tx { "invalid_tag" } else { "busy" })?,
                    Ok(Command::Disconnect {}) => return Ok(()),
                    other => check_idle(events, other, true)?,
                }
            }
        };
        match item {
            Item::End => return Err("ended"),
            Item::Ack(tag) => {
                if waiting.pop_front().map(|(number, _)| number) != Some(tag) {
                    return Err("protocol");
                }
                emit(events, json!({"type":"delivered","tag":tag}))?;
            }
            Item::Message(tag, text) => {
                if tag <= last_rx {
                    return Err("protocol");
                }
                last_rx = tag;
                emit(
                    events,
                    json!({"type":"message","peer":peer,"text":text,"tag":tag}),
                )?;
                link::ack(&mut link.tx, tag).await?;
            }
        }
    }
}

// Both futures run in the same listener task. Losing the advertised relay
// stops sharing immediately, except for a fully committed second endpoint.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Invitation {
    Required,
    Independent,
    Retired,
}

struct Share {
    local: Invite,
    voice: Option<Codec>,
    status: Cell<Invitation>,
}

impl Share {
    fn lost(&self) -> bool {
        self.status.replace(Invitation::Retired) != Invitation::Independent
    }

    fn next(&self) -> Result<()> {
        if self.status.get() == Invitation::Retired {
            return Err("relay_lost");
        }
        self.status.set(Invitation::Required);
        Ok(())
    }
}

async fn conversation(
    ep: &Endpoint,
    share: &Share,
    link: &mut Link,
    inbound: bool,
    input: &mut Commands,
    events: &Output,
) -> Result<()> {
    let local = &share.local;
    let voice = share.voice;
    if !matches!(local.route, Route::Peer(_)) {
        return chat(ep, link, input, events, inbound, voice, None).await;
    }
    let identity = Some(link.conn.remote_id());
    // Only entered after the invitee chose Connect and the inviter accepted.
    // Disconnection and Stop remain live throughout this optional upgrade.
    let switch = {
        let task = timeout(
            Duration::from_secs(28),
            peer::upgrade(
                link,
                local,
                transport(voice, true),
                inbound,
                &mut input.transient,
            ),
        );
        tokio::pin!(task);
        loop {
            tokio::select! {
                result = &mut task => break result.map_err(|_| "timeout")??,
                more = ep.accept() => more.ok_or("lost")?.refuse(),
                msg = input.chat.recv() => match msg.ok_or("lost")? {
                    Ok(Command::Disconnect {}) => return Err("cancelled"),
                    other => check_idle(events, other, false)?,
                }
            }
        }
    };
    let Some(mut session) = switch else {
        input.transient.close().await;
        return chat(ep, link, input, events, inbound, voice, identity).await;
    };
    share.status.set(Invitation::Independent);
    let result = tokio::select! {
        r = chat(ep, &mut session.link, input, events, inbound, voice, identity) => r,
        () = async {
            while let Some(extra) = session.endpoint.accept().await { extra.refuse(); }
        } => Err("lost"),
    };
    session
        .link
        .close(result.is_ok().then_some(link::END))
        .await;
    result
}

async fn session(
    ep: &Endpoint,
    share: &Share,
    mut link: Link,
    inbound: bool,
    input: &mut Commands,
    events: &Output,
) -> &'static str {
    let (reason, signal) = match consent(ep, &mut link, inbound, input, events).await {
        Err(code) => {
            let signal = if inbound && code == "declined" {
                Some(link::DECLINE)
            } else if matches!(code, "timeout" | "cancelled") {
                Some(link::END)
            } else {
                None
            };
            (code, signal)
        }
        Ok(()) => match conversation(ep, share, &mut link, inbound, input, events).await {
            Ok(()) => ("ended", Some(link::END)),
            Err(code) => (code, None),
        },
    };
    tokio::join!(link.close(signal), input.transient.close());
    reason
}

async fn dial(ep: &Endpoint, dest: Invite, input: &mut Commands, events: &Output) -> Result<Link> {
    emit(
        events,
        json!({"type":"connecting","peer":dest.id.to_string()}),
    )?;
    let protocol = if matches!(dest.route, Route::Peer(_)) {
        link::MEET
    } else {
        link::ALPN
    };
    let task = timeout(link::HELLO_LIMIT, Link::outgoing(ep, dest, protocol));
    tokio::pin!(task);
    loop {
        tokio::select! {
            result = &mut task => return result.map_err(|_| "timeout")?,
            more = ep.accept() => more.ok_or("lost")?.refuse(),
            msg = input.chat.recv() => match msg.ok_or("lost")? {
                Ok(Command::Disconnect {}) => return Err("cancelled"),
                other => check_idle(events, other, false)?,
            }
        }
    }
}

async fn listen(
    ep: &Endpoint,
    local: Invite,
    input: &mut Commands,
    events: &Output,
    voice: Option<Codec>,
) -> Result<()> {
    let share = Share {
        local,
        voice,
        status: Cell::new(Invitation::Required),
    };
    let monitor = async {
        if let Route::Relay(url) | Route::Peer(url) = &share.local.route {
            relay::lost(ep, url.clone()).await;
            if share.lost() {
                return;
            }
        }
        std::future::pending::<()>().await;
    };
    tokio::select! {
        biased;
        _ = monitor => Err("relay_lost"),
        result = serve(ep, &share, input, events) => result,
    }
}

async fn serve(ep: &Endpoint, share: &Share, input: &mut Commands, events: &Output) -> Result<()> {
    let local = &share.local;
    let mut ready = json!({"type":"ready","id":local.id.to_string(),"invite":local.encode()});
    match &local.route {
        Route::Direct(addr) => ready["addr"] = json!(addr.to_string()),
        Route::Relay(url) | Route::Peer(url) => {
            let host = url
                .host_str()
                .ok_or("relay_unavailable")?
                .trim_end_matches('.');
            ready["profile"] = json!(if matches!(local.route, Route::Peer(_)) {
                "peer"
            } else {
                "relay"
            });
            ready["relay"] = json!(host);
        }
    }
    emit(events, ready)?;
    let mut inbound = JoinSet::new();
    let protocol = if matches!(local.route, Route::Peer(_)) {
        link::MEET
    } else {
        link::ALPN
    };
    loop {
        share.next()?;
        let (pending, remote) = tokio::select! {
            item = input.chat.recv() => {
                let Some(item) = item else { return Ok(()) };
                match item {
                    Ok(Command::Connect { invite }) => match Invite::parse(&invite, local) {
                        Ok(dest) => {
                            inbound.shutdown().await;
                            (dial(ep, dest, input, events).await, false)
                        }
                        Err(code) => {error(events, code)?;continue;}
                    }
                    Ok(Command::Disconnect {}) => {
                        inbound.shutdown().await;
                        emit(events, json!({"type":"disconnected","reason":"cancelled"}))?;
                        continue;
                    }
                    other => { check_idle(events, other, false)?; continue; }
                }
            }
            attempt = ep.accept() => {
                let attempt = attempt.ok_or("lost")?;
                if inbound.len() >= 4 {
                    attempt.refuse();
                } else {
                    let (token, id) = (local.token, local.id);
                    inbound.spawn(async move {
                        timeout(link::HELLO_LIMIT, async {
                            let conn = attempt.await.map_err(|_| "lost")?;
                            Link::incoming(conn, token, id, protocol).await
                        }).await.ok().and_then(Result::ok)
                    });
                }
                continue;
            }
            result = inbound.join_next(), if !inbound.is_empty() => {
                let Some(Ok(Some(link))) = result else { continue; };
                (Ok(link), true)
            }
        };
        inbound.shutdown().await;
        let reason = match pending {
            Ok(link) => session(ep, share, link, remote, input, events).await,
            Err(code) => code,
        };
        emit(events, json!({"type":"disconnected","reason":reason}))?;
    }
}

fn transport(voice: Option<Codec>, upgraded: bool) -> QuicTransportConfig {
    let quic = QuicTransportConfig::builder()
        .max_concurrent_bidi_streams((if voice.is_some() { 2u32 } else { 1u32 }).into())
        .max_concurrent_uni_streams(0u32.into())
        .stream_receive_window(64_000u32.into())
        .max_idle_timeout(Some(VarInt::from_u32(25_000).into()))
        .keep_alive_interval(Duration::from_secs(6));
    // Only the post-consent endpoint can switch between IP and relay.
    // Iroh's 15 s IP idle default exceeds the 7 s voice heartbeat budget.
    // Retire a silent direct path sooner without delaying call teardown.
    // Iroh configures its relay path separately. Text can probe less often.
    let quic = if upgraded {
        let (idle, probe) = if voice.is_some() {
            (1_500, 480)
        } else {
            (5_000, 1_500)
        };
        quic.default_path_max_idle_timeout(Duration::from_millis(idle))
            .default_path_keep_alive_interval(Duration::from_millis(probe))
    } else {
        quic
    };
    #[cfg(feature = "voice")]
    let quic = if let Some(codec) = voice {
        quic.datagram_send_buffer_size(3 * codec.packet_size())
            .datagram_receive_buffer_size(Some(8 * codec.packet_size()))
    } else {
        quic
    };
    quic.build()
}

pub async fn run(
    config: Command,
    mut input: Commands,
    events: &Output,
    stop: tokio::sync::oneshot::Receiver<()>,
) -> Result<()> {
    let Command::Start(start) = config else {
        return Err("invalid_start");
    };
    #[cfg(feature = "voice")]
    let voice = start.codec();
    #[cfg(not(feature = "voice"))]
    let voice: Option<Codec> = None;
    let (dir, local, peer_mode) = match start {
        Start::Local {
            dir, bind, port, ..
        } if config::allowed(bind) => (dir, Some(SocketAddrV4::new(bind, port)), false),
        Start::Relay { dir, profile, .. } => (dir, None, matches!(profile, Internet::Peer)),
        _ => return Err("invalid_start"),
    };
    let identity = config::identity(&dir, local.is_none())?;
    let mut token = [0u8; 16];
    getrandom::fill(&mut token).map_err(|_| "identity_failed")?;
    let protocol = if peer_mode { link::MEET } else { link::ALPN };
    let builder = Endpoint::builder(presets::Minimal)
        .secret_key(identity)
        .alpns(vec![protocol.to_vec()])
        .transport_config(transport(voice, false))
        .clear_ip_transports()
        .clear_address_lookup()
        .portmapper_config(PortmapperConfig::Disabled);
    let (builder, failure) = if let Some(addr) = local {
        (
            builder
                .bind_addr(SocketAddr::V4(addr))
                .map_err(|_| "bind_failed")?
                .relay_mode(RelayMode::Disabled)
                .dns_resolver(DnsResolver::builder().disable_fallback().build())
                .net_report_config(NetReportConfig::minimal()),
            "bind_failed",
        )
    } else {
        let mut report = NetReportConfig::minimal();
        report.https_probes = true;
        (
            builder
                .relay_mode(RelayMode::Default)
                .dns_resolver(DnsResolver::custom(relay::SystemDns))
                .net_report_config(report),
            "relay_unavailable",
        )
    };
    let until = Instant::now() + Duration::from_secs(if local.is_some() { 10 } else { 12 });
    tokio::pin!(stop);
    let ep = tokio::select! {
        _ = &mut stop => return Ok(()),
        result = tokio::time::timeout_at(until, builder.bind()) =>
            result.map_err(|_| failure)?.map_err(|_| failure)?,
    };
    let result = match (local, ep.bound_sockets().as_slice()) {
        (Some(requested), [SocketAddr::V4(addr)])
            if addr.ip() == requested.ip()
                && addr.port() != 0
                && (requested.port() == 0 || addr.port() == requested.port()) =>
        {
            let local = Invite {
                id: ep.id(),
                route: Route::Direct(*addr),
                token,
            };
            tokio::select! {
                _ = &mut stop => Ok(()),
                result = listen(&ep, local, &mut input, events, voice) => result,
            }
        }
        (None, []) => {
            let internet = async {
                tokio::time::timeout_at(until, ep.online())
                    .await
                    .map_err(|_| failure)?;
                let status = ep
                    .home_relay_status()
                    .get()
                    .into_iter()
                    .find(|s| s.is_connected())
                    .ok_or(failure)?;
                let url = status.url().clone();
                let invite = Invite {
                    id: ep.id(),
                    route: if peer_mode {
                        Route::Peer(url)
                    } else {
                        Route::Relay(url)
                    },
                    token,
                };
                listen(&ep, invite, &mut input, events, voice).await
            };
            tokio::select! {
                _ = &mut stop => Ok(()),
                result = internet => result,
            }
        }
        _ => Err(failure),
    };
    let _ = tokio::join!(
        timeout(Duration::from_secs(2), ep.close()),
        input.transient.close()
    );
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn relay_loss_only_defers_a_committed_connection() {
        let make = || Share {
            local: Invite {
                id: iroh::SecretKey::generate().public(),
                route: Route::Peer(RelayMode::Default.relay_map().urls::<Vec<_>>()[0].clone()),
                token: [3; 16],
            },
            voice: None,
            status: Cell::new(Invitation::Required),
        };
        let fallback = make();
        assert!(fallback.lost());
        assert_eq!(fallback.next(), Err("relay_lost"));
        let upgraded = make();
        upgraded.status.set(Invitation::Independent);
        assert!(!upgraded.lost());
        assert_eq!(upgraded.next(), Err("relay_lost"));
        assert_eq!(upgraded.next(), Err("relay_lost"));
        let reused = make();
        reused.status.set(Invitation::Independent);
        assert_eq!(reused.next(), Ok(()));
        assert!(reused.lost());
    }
}
