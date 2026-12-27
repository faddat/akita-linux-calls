//! Single-peer voice transport. The parent owns dialing UI and Opus processing.
mod config;
mod ipc;

use std::{net::SocketAddr, process::ExitCode, time::Duration};

use config::Action;
use ipc::{Command, Commands, Event, MAX_AUDIO};
use iroh::{
    Endpoint, EndpointAddr, EndpointId, RelayMode, RelayProtocolVersion, SecretKey,
    dns::DnsResolver,
    endpoint::{
        Connection, NetReportConfig, PortmapperConfig, QuicTransportConfig, RecvStream, SendStream,
        VarInt, presets,
    },
};
use tokio::{task::JoinSet, time::timeout};

// Errors are local constants. Never forward exception strings, paths, IDs, network
// addresses or payloads to the controller or the process log.
type Result<T> = std::result::Result<T, &'static str>;

const ALPN: &[u8] = b"akita/voice/1";
const HELLO: u8 = 0xa1;
const CONNECT_TIMEOUT: Duration = Duration::from_secs(8);
const DRAIN_TIMEOUT: Duration = Duration::from_millis(1500);

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    std::panic::set_hook(Box::new(|_| eprintln!("akita-iroh: internal_error")));
    match execute().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(token) => {
            eprintln!("akita-iroh: {token}");
            ExitCode::FAILURE
        }
    }
}

async fn execute() -> Result<()> {
    match config::arguments()? {
        Action::Keygen(path) => config::keygen(&path),
        Action::Run { key, bind, peer } => {
            let key = config::load_key(&key)?;
            if key.public() == peer.id {
                return Err("self_peer");
            }
            let endpoint = bind_endpoint(key, bind, &peer).await?;
            let result = run(&endpoint, peer, ipc::stdin()).await;
            endpoint.close().await;
            result
        }
    }
}

async fn bind_endpoint(key: SecretKey, bind: SocketAddr, peer: &EndpointAddr) -> Result<Endpoint> {
    let mut dns = DnsResolver::builder().disable_fallback();
    let mut relay = RelayMode::Disabled;
    let mut report = NetReportConfig::minimal();
    if let Some(url) = peer.relay_urls().next() {
        dns = dns.with_system_defaults();
        relay = RelayMode::custom([url.clone()]);
        report.https_probes = true;
    }
    let transport = QuicTransportConfig::builder()
        .max_concurrent_bidi_streams(1u32.into())
        .max_concurrent_uni_streams(0u32.into())
        .stream_receive_window(4096u32.into())
        .max_idle_timeout(Some(VarInt::from_u32(15_000).into()))
        .datagram_send_buffer_size(8 * MAX_AUDIO)
        .datagram_receive_buffer_size(Some(16 * MAX_AUDIO))
        .build();
    Endpoint::builder(presets::Minimal)
        .secret_key(key)
        .alpns(vec![ALPN.to_vec()])
        .transport_config(transport)
        // Remove BOTH implicit wildcard sockets before binding the requested one.
        .clear_ip_transports()
        .bind_addr(bind)
        .map_err(|_| "bad_bind")?
        .clear_address_lookup()
        .relay_mode(relay)
        .min_relay_protocol_version(RelayProtocolVersion::V3)
        .dns_resolver(dns.build())
        .portmapper_config(PortmapperConfig::Disabled)
        .net_report_config(report)
        .bind()
        .await
        .map_err(|_| "bind_failed")
}

struct Session {
    conn: Connection,
    send: SendStream,
    recv: RecvStream,
}

impl Session {
    async fn open(conn: Connection, peer: EndpointId, incoming: bool) -> Option<Self> {
        // Wait for the authenticated handshake. In particular, do not use 0-RTT
        // or pass any peer data to the controller before checking the identity.
        if conn.remote_id() != peer
            || conn.alpn() != ALPN
            || conn.max_datagram_size().unwrap_or(0) < MAX_AUDIO
        {
            conn.close(1u32.into(), &[]);
            return None;
        }
        let (mut send, mut recv) = if incoming {
            conn.accept_bi().await.ok()?
        } else {
            let (mut send, recv) = conn.open_bi().await.ok()?;
            // The first byte makes the stream visible to accept_bi(). Wait for
            // the receiver's reply so a rejected caller never sees "connected".
            send.write_all(&[HELLO]).await.ok()?;
            (send, recv)
        };
        let mut hello = [0];
        recv.read_exact(&mut hello).await.ok()?;
        if hello != [HELLO] {
            return None;
        }
        if incoming {
            send.write_all(&[HELLO]).await.ok()?;
        }
        Some(Self { conn, send, recv })
    }

    async fn send_control(&mut self, code: u8) -> Result<()> {
        timeout(DRAIN_TIMEOUT, self.send.write_all(&[code]))
            .await
            .map_err(|_| "session_failed")?
            .map_err(|_| "session_failed")
    }

    // A QUIC connection close can discard unread stream data. Exchange FINs
    // first, so "decline"/"hangup" immediately before disconnect still arrive.
    async fn finish(&mut self, remote_finished: bool) -> Result<()> {
        if self.send.finish().is_err() {
            return Ok(());
        }
        let drain = async {
            if !remote_finished {
                let mut byte = [0];
                while let Ok(Some(1)) = self.recv.read(&mut byte).await {
                    Event::control(byte[0])?.emit()?;
                }
            }
            let _ = self.send.stopped().await;
            Ok(())
        };
        timeout(DRAIN_TIMEOUT, drain).await.unwrap_or(Ok(()))
    }

    /// Returns true only when the controller requests process shutdown.
    async fn serve(&mut self, endpoint: &Endpoint, commands: &mut Commands) -> Result<bool> {
        let mut byte = [0];
        loop {
            tokio::select! {
                command = commands.recv() => match command.unwrap_or(Ok(Command::Quit)) {
                    Ok(Command::Quit) => {
                        self.finish(false).await?;
                        return Ok(true);
                    }
                    Ok(Command::Disconnect) => {
                        self.finish(false).await?;
                        return Ok(false);
                    }
                    Ok(Command::Connect) => Event::Error { data: "already_connected" }.emit()?,
                    Ok(Command::Control(code)) => self.send_control(code).await?,
                    Ok(Command::Audio(bytes)) => {
                        self.conn.send_datagram(bytes.into()).map_err(|_| "session_failed")?;
                    }
                    Err(data) => Event::Error { data }.emit()?,
                },
                result = self.recv.read(&mut byte) => match result {
                    Ok(Some(1)) => Event::control(byte[0])?.emit()?,
                    Ok(None) => {
                        self.finish(true).await?;
                        return Ok(false);
                    }
                    _ => return Err("session_failed"),
                },
                packet = self.conn.read_datagram() => {
                    let bytes = packet.map_err(|_| "session_failed")?;
                    if (1..=MAX_AUDIO).contains(&bytes.len()) {
                        Event::audio(&bytes).emit()?;
                    }
                }
                request = endpoint.accept() => request.ok_or("endpoint_closed")?.refuse(),
            }
        }
    }
}

async fn run(endpoint: &Endpoint, peer: EndpointAddr, mut commands: Commands) -> Result<()> {
    Event::Ready.emit()?;
    let mut outgoing = JoinSet::new();
    let mut incoming = JoinSet::new();
    loop {
        let (mut session, from_peer) = tokio::select! {
            command = commands.recv() => {
                match command.unwrap_or(Ok(Command::Quit)) {
                    Ok(Command::Quit) => break,
                    Ok(Command::Disconnect) => {
                        incoming.shutdown().await;
                        if !outgoing.is_empty() {
                            outgoing.shutdown().await;
                            Event::Disconnected.emit()?;
                        }
                    }
                    Ok(Command::Connect) if outgoing.is_empty() => {
                        let ep = endpoint.clone();
                        let dest = peer.clone();
                        outgoing.spawn(async move {
                            timeout(CONNECT_TIMEOUT, async {
                                let conn = ep.connect(dest.clone(), ALPN).await.ok()?;
                                Session::open(conn, dest.id, false).await
                            }).await.ok().flatten()
                        });
                    }
                    Ok(Command::Connect) => Event::Error { data: "already_connected" }.emit()?,
                    Ok(_) => Event::Error { data: "not_connected" }.emit()?,
                    Err(data) => Event::Error { data }.emit()?,
                }
                continue;
            }
            request = endpoint.accept() => {
                let request = request.ok_or("endpoint_closed")?;
                if !outgoing.is_empty() && endpoint.id() < peer.id {
                    // For simultaneous dials the lower ID's outgoing path wins.
                    request.ignore();
                } else if incoming.len() >= 4 {
                    request.refuse();
                } else {
                    let id = peer.id;
                    incoming.spawn(async move {
                        timeout(CONNECT_TIMEOUT, async {
                            Session::open(request.await.ok()?, id, true).await
                        }).await.ok().flatten()
                    });
                }
                continue;
            }
            result = incoming.join_next(), if !incoming.is_empty() => {
                let Some(Ok(Some(session))) = result else { continue };
                (session, true)
            }
            result = outgoing.join_next(), if !outgoing.is_empty() => {
                let Some(Ok(Some(session))) = result else {
                    Event::Error { data: "connect_failed" }.emit()?;
                    Event::Disconnected.emit()?;
                    continue;
                };
                (session, false)
            }
        };
        incoming.shutdown().await;
        outgoing.shutdown().await;
        Event::Connected {
            incoming: from_peer,
        }
        .emit()?;
        let result = session.serve(endpoint, &mut commands).await;
        session.conn.close(0u32.into(), &[]);
        match result {
            Err("session_failed") => Event::Error {
                data: "session_failed",
            }
            .emit()?,
            Err(data) => return Err(data),
            Ok(_) => {}
        }
        Event::Disconnected.emit()?;
        if matches!(result, Ok(true)) {
            break;
        }
    }
    Ok(())
}
