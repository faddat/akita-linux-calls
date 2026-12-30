// SPDX-License-Identifier: GPL-2.0-only
//! The Internet profile uses the platform resolver, with no TXT discovery,
//! custom DNS server or public-resolver fallback.
use iroh::{
    Endpoint, RelayUrl, Watcher,
    dns::{BoxIter, DnsError, Resolver, TxtRecordData},
};
use std::{
    future::Future,
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
    pin::Pin,
};

type Answer<T> = Pin<Box<dyn Future<Output = Result<BoxIter<T>, DnsError>> + Send + 'static>>;

#[derive(Debug)]
pub struct SystemDns;

fn resolve<T: Send + 'static>(host: String, pick: fn(IpAddr) -> Option<T>) -> Answer<T> {
    Box::pin(async move {
        let found = tokio::net::lookup_host((host.as_str(), 443)).await;
        let addresses: Vec<_> = found
            .into_iter()
            .flatten()
            .filter_map(|s| pick(s.ip()))
            .collect();
        Ok(Box::new(addresses.into_iter()) as BoxIter<T>)
    })
}

impl Resolver for SystemDns {
    fn lookup_ipv4(&self, host: String) -> Answer<Ipv4Addr> {
        resolve(host, |ip| match ip {
            IpAddr::V4(a) => Some(a),
            _ => None,
        })
    }
    fn lookup_ipv6(&self, host: String) -> Answer<Ipv6Addr> {
        resolve(host, |ip| match ip {
            IpAddr::V6(a) => Some(a),
            _ => None,
        })
    }
    fn lookup_txt(&self, _host: String) -> Answer<TxtRecordData> {
        Box::pin(async { Ok(Box::new(std::iter::empty()) as BoxIter<TxtRecordData>) })
    }
    fn clear_cache(&self) {}
    fn reset(&self) -> Box<dyn Resolver> {
        Box::new(Self)
    }
}

// End this sharing session on losing the advertised home relay. Continuing
// to offer an old invitation after a network change is misleading.
pub async fn lost(ep: &Endpoint, url: RelayUrl) {
    let mut monitor = ep.home_relay_status();
    let mut states = monitor.get();
    while states.iter().any(|s| s.is_connected() && *s.url() == url) {
        match monitor.updated().await {
            Ok(new) => states = new,
            Err(_) => break,
        }
    }
}
