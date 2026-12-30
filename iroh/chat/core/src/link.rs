// SPDX-License-Identifier: GPL-2.0-only
//! Wire format on the one authenticated bidirectional QUIC stream.
//! Keep reader state across application sends. read_exact is not cancel-safe.
use std::time::Duration;

use iroh::{
    Endpoint, EndpointAddr, EndpointId,
    endpoint::{Connection, RecvStream, SendStream},
};
use tokio::time::timeout;

use crate::{
    Result,
    config::{Invite, MAX_TEXT, Route, valid_tag, valid_text},
};

pub const ALPN: &[u8] = b"manjaro-mobile/chat/1";
// Distinct protocols prevent a rewritten invite prefix from activating a
// different consent flow, even for the same persistent Internet identity.
pub const MEET: &[u8] = b"manjaro-mobile/meet/1";
pub const SESSION: &[u8] = b"manjaro-mobile/peer/1";
pub const HELLO_LIMIT: Duration = Duration::from_secs(9);
const WRITE_LIMIT: Duration = Duration::from_secs(4);
const HELLO: u8 = 1;
pub const ACCEPT: u8 = 2;
pub const DECLINE: u8 = 3;
pub const END: u8 = 4;
const MESSAGE: u8 = 5;
const ACK: u8 = 6;

pub enum Item {
    Message(u32, String),
    Ack(u32),
    End,
}

pub struct Link {
    pub conn: Connection,
    pub tx: SendStream,
    pub rx: RecvStream,
}

impl Link {
    pub async fn outgoing(ep: &Endpoint, dest: Invite, protocol: &'static [u8]) -> Result<Self> {
        let peer = EndpointAddr::new(dest.id);
        let remote = match dest.route {
            Route::Direct(addr) => peer.with_ip_addr(addr.into()),
            Route::Relay(url) | Route::Peer(url) => peer.with_relay_url(url),
        };
        let conn = ep
            .connect(remote, protocol)
            .await
            .map_err(|_| "unreachable")?;
        if conn.remote_id() != dest.id || conn.alpn() != protocol {
            return Err("protocol");
        }
        let (mut tx, rx) = conn.open_bi().await.map_err(|_| "lost")?;
        let mut greeting = [0; 17];
        greeting[0] = HELLO;
        greeting[1..].copy_from_slice(&dest.token);
        write(&mut tx, &greeting).await?;
        Ok(Self { conn, tx, rx })
    }

    pub async fn incoming(
        conn: Connection,
        token: [u8; 16],
        local: EndpointId,
        protocol: &'static [u8],
    ) -> Result<Self> {
        if conn.alpn() != protocol || conn.remote_id() == local {
            return Err("protocol");
        }
        let (tx, mut rx) = conn.accept_bi().await.map_err(|_| "lost")?;
        let mut greeting = [0; 17];
        rx.read_exact(&mut greeting).await.map_err(|_| "lost")?;
        if greeting[0] != HELLO || greeting[1..] != token {
            return Err("protocol");
        }
        Ok(Self { conn, tx, rx })
    }

    pub async fn close(&mut self, code: Option<u8>) {
        // A connection close can discard outstanding stream data. Wait
        // briefly for the QUIC FIN to be acknowledged before retiring it.
        let _ = timeout(Duration::from_millis(800), async {
            if let Some(code) = code {
                let _ = self.tx.write_all(&[code]).await;
            }
            if self.tx.finish().is_ok() {
                let _ = self.tx.stopped().await;
            }
        })
        .await;
        self.conn.close(0u32.into(), &[]);
    }
}

pub async fn write(tx: &mut SendStream, data: &[u8]) -> Result<()> {
    timeout(WRITE_LIMIT, tx.write_all(data))
        .await
        .map_err(|_| "timeout")?
        .map_err(|_| "lost")
}

pub async fn send(tx: &mut SendStream, tag: u32, text: &str) -> Result<()> {
    let mut bytes = Vec::with_capacity(7 + text.len());
    bytes.push(MESSAGE);
    bytes.extend_from_slice(&tag.to_be_bytes());
    bytes.extend_from_slice(&(text.len() as u16).to_be_bytes());
    bytes.extend_from_slice(text.as_bytes());
    write(tx, &bytes).await
}

pub async fn ack(tx: &mut SendStream, tag: u32) -> Result<()> {
    let mut bytes = [ACK; 5];
    bytes[1..].copy_from_slice(&tag.to_be_bytes());
    write(tx, &bytes).await
}

pub async fn read(rx: &mut RecvStream) -> Result<Item> {
    let mut kind = [0u8; 1];
    rx.read_exact(&mut kind).await.map_err(|_| "lost")?;
    match kind[0] {
        END => return Ok(Item::End),
        ACK | MESSAGE => (),
        _ => return Err("protocol"),
    }
    timeout(WRITE_LIMIT, async {
        let mut tag = [0; 4];
        rx.read_exact(&mut tag).await.map_err(|_| "lost")?;
        let tag = u32::from_be_bytes(tag);
        valid_tag(tag).map_err(|_| "protocol")?;
        if kind[0] == ACK {
            return Ok(Item::Ack(tag));
        }
        let mut len = [0; 2];
        rx.read_exact(&mut len).await.map_err(|_| "lost")?;
        let len = u16::from_be_bytes(len) as usize;
        if !(1..=MAX_TEXT).contains(&len) {
            return Err("protocol");
        }
        let mut text = vec![0; len];
        rx.read_exact(&mut text).await.map_err(|_| "lost")?;
        let text = String::from_utf8(text).map_err(|_| "protocol")?;
        valid_text(&text).map_err(|_| "protocol")?;
        Ok(Item::Message(tag, text))
    })
    .await
    .map_err(|_| "timeout")?
}
