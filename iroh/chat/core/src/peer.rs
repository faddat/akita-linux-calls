// SPDX-License-Identifier: GPL-2.0-only
//! Optional Internet peer mode. The invitation and human consent always use
//! a relay-only endpoint. Iroh can exchange addresses during a handshake,
//! before application hooks run. Never give the listening identity an IP
//! transport. Introduce two fresh, short-lived endpoints to each other only
//! over the already authenticated and accepted connection.

use std::time::Duration;

use iroh::{
    Endpoint, EndpointId, RelayMode, Watcher,
    dns::DnsResolver,
    endpoint::{
        Connection, IncomingAddr, NetReportConfig, PortmapperConfig, QuicTransportConfig, presets,
    },
};
use tokio::time::timeout;

use crate::{
    Result,
    config::{Invite, Route},
    link::{self, Link},
    relay,
};

const PREPARE: Duration = Duration::from_secs(8);
const ESTABLISH: Duration = Duration::from_secs(8);
const MAX_OFFER: usize = 256;
const FALLBACK: u8 = 0x30;
const SWITCH: u8 = 0x31;

struct Candidate {
    endpoint: Endpoint,
    invite: Invite,
}

// Keep the last handle outside the cancellable registration, introduction
// and chat futures. Stop can win a select even during an earlier close.
#[derive(Default)]
pub(crate) struct Transient(Option<Endpoint>);

impl Transient {
    pub(crate) async fn close(&mut self) {
        if let Some(endpoint) = &self.0 {
            let _ = timeout(Duration::from_secs(2), endpoint.close()).await;
            self.0 = None;
        }
    }
}

pub(crate) struct Session {
    pub endpoint: Endpoint,
    pub link: Link,
}

async fn prepare(quic: QuicTransportConfig, owner: &mut Transient) -> Option<Candidate> {
    let mut report = NetReportConfig::minimal();
    report.https_probes = true;
    let mut token = [0; 16];
    getrandom::fill(&mut token).ok()?;
    // A new builder supplies an ephemeral identity and the default IP
    // transports. Do not publish addresses, listen for unsolicited peers
    // or request any permanent changes from the router.
    let endpoint = Endpoint::builder(presets::Minimal)
        .alpns(vec![link::SESSION.to_vec()])
        .transport_config(quic)
        .clear_address_lookup()
        .portmapper_config(PortmapperConfig::Disabled)
        .relay_mode(RelayMode::Default)
        .dns_resolver(DnsResolver::custom(relay::SystemDns))
        .net_report_config(report)
        .bind()
        .await
        .ok()?;
    owner.0 = Some(endpoint.clone());
    endpoint.online().await;
    let home = endpoint
        .home_relay_status()
        .get()
        .into_iter()
        .find(|s| s.is_connected())?;
    let invite = Invite {
        id: endpoint.id(),
        route: Route::Peer(home.url().clone()),
        token,
    };
    Some(Candidate { endpoint, invite })
}

fn parse_offer(data: &[u8], local: &Invite, sender: EndpointId) -> Result<Option<Invite>> {
    if data.is_empty() {
        return Ok(None);
    }
    let text = std::str::from_utf8(data).map_err(|_| "protocol")?;
    // Invite::parse enforces the exact, compiled relay allowlist. No IP
    // literals or arbitrary resolver targets are accepted over this stream.
    let offer = Invite::parse(text, local).map_err(|_| "protocol")?;
    if !matches!(offer.route, Route::Peer(_)) || offer.id == sender || offer.encode() != text {
        return Err("protocol");
    }
    Ok(Some(offer))
}

async fn offers(
    start: &mut Link,
    local: &Invite,
    candidate: Option<&Candidate>,
) -> Result<Option<Invite>> {
    let text = candidate.map(|c| c.invite.encode()).unwrap_or_default();
    if text.len() > MAX_OFFER {
        return Err("protocol");
    }
    let mut record = (text.len() as u16).to_be_bytes().to_vec();
    record.extend_from_slice(text.as_bytes());
    link::write(&mut start.tx, &record).await?;
    let mut length = [0; 2];
    start.rx.read_exact(&mut length).await.map_err(|_| "lost")?;
    let size = usize::from(u16::from_be_bytes(length));
    if size > MAX_OFFER {
        return Err("protocol");
    }
    let mut data = [0; MAX_OFFER];
    if size > 0 {
        start
            .rx
            .read_exact(&mut data[..size])
            .await
            .map_err(|_| "lost")?;
    }
    parse_offer(&data[..size], local, start.conn.remote_id())
}

fn allowed_attempt(addr: &IncomingAddr, expected: EndpointId) -> bool {
    matches!(addr, IncomingAddr::Relay { endpoint_id, .. } if *endpoint_id == expected)
}

async fn establish(candidate: &Candidate, destination: Invite, inbound: bool) -> Result<Link> {
    let ep = &candidate.endpoint;
    let local = &candidate.invite;
    if destination.id == local.id {
        return Err("protocol");
    }
    if inbound {
        // Start over the agreed peer's relay only. No handshake is started
        // for unsolicited IP packets or a different relay identity.
        let incoming = loop {
            let attempt = ep.accept().await.ok_or("lost")?;
            if allowed_attempt(&attempt.remote_addr(), destination.id) {
                break attempt;
            }
            attempt.refuse();
        };
        let conn = incoming.await.map_err(|_| "lost")?;
        if conn.remote_id() != destination.id {
            return Err("protocol");
        }
        let mut result = Link::incoming(conn, local.token, local.id, link::SESSION).await?;
        // Prove possession of both directions of the accepted introduction.
        link::write(&mut result.tx, &destination.token).await?;
        Ok(result)
    } else {
        let mut result = Link::outgoing(ep, destination, link::SESSION).await?;
        let mut proof = [0; 16];
        result.rx.read_exact(&mut proof).await.map_err(|_| "lost")?;
        if proof != local.token {
            return Err("protocol");
        }
        Ok(result)
    }
}

fn agreed(success: bool, peer: u8) -> Result<bool> {
    match peer {
        FALLBACK => Ok(false),
        SWITCH => Ok(success),
        _ => Err("protocol"),
    }
}

/// Both sides must commit on the original stream. A transport failure can
/// leave that stream usable for chat. Invalid introductions abort the session.
pub(crate) async fn upgrade(
    start: &mut Link,
    local: &Invite,
    quic: QuicTransportConfig,
    inbound: bool,
    owner: &mut Transient,
) -> Result<Option<Session>> {
    if !matches!(local.route, Route::Peer(_))
        || start.conn.alpn() != link::MEET
        || owner.0.is_some()
    {
        return Err("protocol");
    }
    let candidate = timeout(PREPARE, prepare(quic, owner)).await.ok().flatten();
    negotiate(start, local, candidate, inbound).await
}

async fn negotiate(
    start: &mut Link,
    local: &Invite,
    candidate: Option<Candidate>,
    inbound: bool,
) -> Result<Option<Session>> {
    let other = offers(start, local, candidate.as_ref()).await?;
    let session = match (candidate, other) {
        (Some(c), Some(dest)) => match timeout(ESTABLISH, establish(&c, dest, inbound)).await {
            Ok(Ok(link)) => Some(Session {
                endpoint: c.endpoint,
                link,
            }),
            Ok(Err("protocol")) => return Err("protocol"),
            _ => None,
        },
        _ => None,
    };
    let outcome = if session.is_some() { SWITCH } else { FALLBACK };
    link::write(&mut start.tx, &[outcome]).await?;
    let mut result = [0];
    start.rx.read_exact(&mut result).await.map_err(|_| "lost")?;
    if agreed(session.is_some(), result[0])? {
        Ok(session)
    } else {
        Ok(None)
    }
}

// Report only the selected data path. An available direct path is not
// evidence that the connection actually uses it. Keep addresses out of IPC.
pub(crate) fn selected(conn: &Connection) -> &'static str {
    let paths = conn.paths();
    match paths.iter().find(|p| p.is_selected()) {
        Some(p) if p.is_ip() => "direct",
        Some(p) if p.is_relay() => "relay",
        _ => "checking",
    }
}

// Route notifications are advisory. QUIC can still have a buffered
// receipt or END after the path observer closes. Leave EOF to link::read.
pub(crate) async fn change(conn: &Connection, old: &'static str) -> Option<&'static str> {
    let mut stream = conn.paths_stream();
    loop {
        if conn.close_reason().is_some() {
            return None;
        }
        let current = selected(conn);
        if current != old {
            return Some(current);
        }
        let active = |p: &iroh::endpoint::Path<'_>| p.is_selected() && (p.is_ip() || p.is_relay());
        if old == "checking" {
            stream.wait_any(active).await?;
        } else {
            stream
                .wait_none(|p| active(p) && p.is_ip() == (old == "direct"))
                .await?;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use iroh::SecretKey;

    fn invite() -> Invite {
        Invite {
            id: SecretKey::generate().public(),
            route: Route::Peer(RelayMode::Default.relay_map().urls::<Vec<_>>()[0].clone()),
            token: [11; 16],
        }
    }

    #[test]
    fn introductions_require_fresh_ids_and_a_canonical_peer_record() {
        let me = invite();
        let partner = invite();
        let replacement = invite();
        let parse = |data: &[u8]| parse_offer(data, &me, partner.id);
        assert!(parse(&[]).unwrap().is_none());
        let wire = replacement.encode();
        let found = parse(wire.as_bytes()).unwrap().unwrap();
        assert_eq!(found.id, replacement.id);
        assert_eq!(found.token, replacement.token);
        for bad in [
            me.encode(),
            partner.encode(),
            format!(" {wire}"),
            format!("{wire}\n"),
            wire.replace("mmp1.", "mmr1."),
            wire.replace("mmp1.", "mm1."),
            "mmp1.".to_owned(),
            "x".repeat(MAX_OFFER + 1),
        ] {
            assert!(parse(bad.as_bytes()).is_err());
        }
        assert!(parse(&[0xff]).is_err());
    }

    #[test]
    fn reject_unintroduced_connections_before_accepting() {
        let id = invite().id;
        let relay = IncomingAddr::Relay {
            url: RelayMode::Default.relay_map().urls::<Vec<_>>()[0].clone(),
            endpoint_id: id,
        };
        assert!(allowed_attempt(&relay, id));
        assert!(!allowed_attempt(&relay, invite().id));
        assert!(!allowed_attempt(
            &IncomingAddr::Ip("127.0.0.1:10000".parse().unwrap()),
            id
        ));
    }

    #[test]
    fn switch_requires_agreement_from_both_ends() {
        assert_eq!(agreed(true, SWITCH), Ok(true));
        assert_eq!(agreed(false, SWITCH), Ok(false));
        for local in [true, false] {
            assert_eq!(agreed(local, FALLBACK), Ok(false));
            for byte in (0..=255).filter(|v| ![FALLBACK, SWITCH].contains(v)) {
                assert_eq!(agreed(local, byte), Err("protocol"));
            }
        }
        assert!(
            link::ALPN != link::MEET && link::MEET != link::SESSION && link::SESSION != link::ALPN
        );
    }

    #[tokio::test(flavor = "current_thread")]
    async fn one_missing_offer_leaves_a_synchronized_chat_stream() {
        // Use only loopback for the two already-consented streams. The
        // synthetic offer must never be dialed, even by the prepared side.
        async fn local() -> Endpoint {
            Endpoint::builder(presets::Minimal)
                .clear_address_lookup()
                .clear_ip_transports()
                .bind_addr("127.0.0.1:0")
                .unwrap()
                .relay_mode(RelayMode::Disabled)
                .portmapper_config(PortmapperConfig::Disabled)
                .net_report_config(NetReportConfig::minimal())
                .dns_resolver(DnsResolver::builder().disable_fallback().build())
                .alpns(vec![link::MEET.to_vec()])
                .bind()
                .await
                .unwrap()
        }
        timeout(Duration::from_secs(10), async {
            let a = local().await;
            let b = local().await;
            let std::net::SocketAddr::V4(addr) = b.bound_sockets()[0] else { panic!() };
            let direct = Invite { id: b.id(), token: [22; 16], route: Route::Direct(addr) };
            let (outgoing, incoming) = tokio::join!(
                Link::outgoing(&a, direct, link::MEET),
                async {
                    let conn = b.accept().await.unwrap().await.unwrap();
                    Link::incoming(conn, [22; 16], b.id(), link::MEET).await
                }
            );
            let (mut left, mut right) = (outgoing.unwrap(), incoming.unwrap());
            assert_eq!(selected(&left.conn), "direct");
            let me = Invite { id: a.id(), ..invite() };
            let other = Invite { id: b.id(), ..invite() };
            for (x, y) in [(false, false), (false, true), (true, false)] {
                let one = x.then(|| Candidate { endpoint: a.clone(), invite: invite() });
                let two = y.then(|| Candidate { endpoint: b.clone(), invite: invite() });
                let (l, r) = tokio::join!(
                    negotiate(&mut left, &me, one, false),
                    negotiate(&mut right, &other, two, true)
                );
                assert!(l.unwrap().is_none() && r.unwrap().is_none());
                link::send(&mut left.tx, 1, "hello").await.unwrap();
                assert!(matches!(link::read(&mut right.rx).await, Ok(link::Item::Message(1, text)) if text == "hello"));
                link::ack(&mut right.tx, 1).await.unwrap();
                assert!(matches!(link::read(&mut left.rx).await, Ok(link::Item::Ack(1))));
            }
            left.close(Some(link::END)).await;
            right.conn.closed().await;
            assert_eq!(change(&right.conn, "direct").await, None);
            assert!(matches!(link::read(&mut right.rx).await, Ok(link::Item::End)));
            drop((left, right));
            let mut transient = Transient(Some(a.clone()));
            tokio::join!(transient.close(), b.close());
            assert!(transient.0.is_none());
            transient.close().await;
        }).await.unwrap();
    }
}
