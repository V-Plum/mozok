//! Довіра до сервера в домашній мережі (AH-187). Сервер Mozok має власний кореневий сертифікат (core/aihome_cc/web_tls.py);
//! клієнт запам'ятовує його під час під'єднання й далі приймає лише сертифікати, підписані ним. Ім'я в сертифікаті не
//! звіряємо: цей корінь належить одному серверу, а його адреса в домашній мережі може змінитись раніше за сертифікат.
//! Сторінку перевіряє той самий корінь (webview.rs), але лише коли сертифіката не знає Windows: доданий у її сховище корінь
//! WebView2 приймає сам. Знайомство й періодична перевірка (mode.rs) дивляться лише на запам'ятований.

use std::io::{Read, Write};
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::{CryptoProvider, ring, verify_tls12_signature, verify_tls13_signature};
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{CertificateError, ClientConfig, ClientConnection, DigitallySignedStruct, Error, SignatureScheme, StreamOwned};
use sha2::{Digest, Sha256};

/// Чи це сертифікат із таким відбитком SHA-256 («AB:CD:…», як його називає ядро).
pub fn same(cert: &[u8], print: &str) -> bool {
    let hex: Vec<String> = Sha256::digest(cert).iter().map(|b| format!("{b:02X}")).collect();
    hex.join(":") == print
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Bad {
    /// Сертифікат підписано не тим коренем або він узагалі не сертифікат Mozok.
    Key,
    /// Строк сертифіката не збігається з годинником цього комп'ютера.
    Clock,
}

/// Чи підписано сертифікат сервера цим коренем.
pub fn check(leaf: &[u8], ca: &[u8], now: UnixTime) -> Result<(), Bad> {
    let (leaf, ca) = (CertificateDer::from(leaf), CertificateDer::from(ca));
    let anchor = webpki::anchor_from_trusted_cert(&ca).map_err(|_| Bad::Key)?;
    let cert = webpki::EndEntityCert::try_from(&leaf).map_err(|_| Bad::Key)?;
    cert.verify_for_usage(
        &[webpki::ring::ECDSA_P256_SHA256],
        &[anchor],
        &[],
        now,
        webpki::KeyUsage::server_auth(),
        None,
        None,
    )
    .map(|_| ())
    .map_err(|e| match e {
        webpki::Error::CertExpired { .. } | webpki::Error::CertNotValidYet { .. } => Bad::Clock,
        _ => Bad::Key,
    })
}

/// Відбиток кореня, який людина звіряє очима: «A1B2 C3D4 E5F6 0718 293A», той самий вигляд, що й у вікні сервера.
pub fn short(ca: &[u8]) -> String {
    let hex: Vec<String> = Sha256::digest(ca).iter().take(10).map(|b| format!("{b:02X}")).collect();
    hex.chunks(2).map(|p| p.concat()).collect::<Vec<_>>().join(" ")
}

/// Сертифікати, з якими відповів сервер.
#[derive(Debug, Clone)]
pub struct Seen {
    pub ca: Vec<u8>,
    pub leaf: Vec<u8>,
}

#[derive(Debug)]
struct Verifier {
    /// Корінь, якому вже довіряємо; None — знайомство: беремо той, що надіслав сервер.
    ca: Option<Vec<u8>>,
    seen: Mutex<Result<Seen, Bad>>,
    provider: Arc<CryptoProvider>,
}

impl ServerCertVerifier for Verifier {
    fn verify_server_cert(
        &self,
        leaf: &CertificateDer<'_>,
        chain: &[CertificateDer<'_>],
        _name: &ServerName<'_>,
        _ocsp: &[u8],
        now: UnixTime,
    ) -> Result<ServerCertVerified, Error> {
        let sent = chain.last().map(|c| c.as_ref().to_vec());
        let got = match self.ca.clone().or(sent) {
            Some(ca) => check(leaf, &ca, now).map(|_| Seen { ca, leaf: leaf.as_ref().to_vec() }),
            None => Err(Bad::Key),
        };
        let ok = got.is_ok();
        *self.seen.lock().unwrap() = got;
        if ok { Ok(ServerCertVerified::assertion()) } else { Err(Error::InvalidCertificate(CertificateError::UnknownIssuer)) }
    }

    fn verify_tls12_signature(&self, m: &[u8], c: &CertificateDer<'_>, d: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> {
        verify_tls12_signature(m, c, d, &self.provider.signature_verification_algorithms)
    }

    fn verify_tls13_signature(&self, m: &[u8], c: &CertificateDer<'_>, d: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> {
        verify_tls13_signature(m, c, d, &self.provider.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider.signature_verification_algorithms.supported_schemes()
    }
}

pub enum Fail {
    /// Нема з'єднання.
    Gone,
    /// За адресою відповідають, але не TLS: сервер, старіший за шифрування.
    NotTls,
    /// З'єднання обірвано посеред рукостискання: сервер запускається, зупиняється чи ще не має сертифіката.
    Cut,
    Cert(Bad),
}

fn dial(addr: &SocketAddr) -> std::io::Result<TcpStream> {
    let s = TcpStream::connect_timeout(addr, Duration::from_secs(3))?;
    s.set_read_timeout(Some(Duration::from_secs(4)))?;
    s.set_write_timeout(Some(Duration::from_secs(4)))?;
    Ok(s)
}

fn talk(mut s: impl Read + Write, request: &str) -> std::io::Result<Vec<u8>> {
    s.write_all(request.as_bytes())?;
    s.flush()?;
    let mut raw = Vec::new();
    // Сервер може закрити з'єднання без прощання TLS: відповідь, яка вже прийшла, від цього не гірша.
    match s.take(64 * 1024).read_to_end(&mut raw) {
        Err(e) if raw.is_empty() => Err(e),
        _ => Ok(raw),
    }
}

pub fn plain(addr: &SocketAddr, request: &str) -> std::io::Result<Vec<u8>> {
    talk(dial(addr)?, request)
}

/// Запит шифрованим каналом: (відповідь, сертифікати сервера). Із заданим ca приймається лише він. host — як сервер
/// названо в адресі вікна: за іменем і за адресою він відповідає різними сертифікатами, а вікну потрібен саме свій.
pub fn secure(addr: &SocketAddr, host: &str, request: &str, ca: Option<Vec<u8>>) -> Result<(Vec<u8>, Seen), Fail> {
    let mut tcp = dial(addr).map_err(|_| Fail::Gone)?;
    // rustls радить інший набір заради квантовостійких ключів; Python у ядрі їх однаково ще не вміє, а той набір тягне збірку на C.
    #[allow(deprecated)]
    let provider = Arc::new(ring::default_provider());
    let verifier = Arc::new(Verifier { ca, seen: Mutex::new(Err(Bad::Key)), provider: provider.clone() });
    let config = ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|_| Fail::Gone)?
        .dangerous()
        .with_custom_certificate_verifier(verifier.clone())
        .with_no_client_auth();
    let ip: IpAddr = addr.ip();
    let mut tls = ClientConnection::new(Arc::new(config), ServerName::try_from(host.to_string()).unwrap_or(ServerName::from(ip))).map_err(|_| Fail::Gone)?;
    while tls.is_handshaking() {
        if let Err(e) = tls.complete_io(&mut tcp) {
            return Err(match e.get_ref().and_then(|e| e.downcast_ref::<Error>()) {
                Some(Error::InvalidCertificate(_)) => Fail::Cert(verifier.seen.lock().unwrap().clone().err().unwrap_or(Bad::Key)),
                Some(Error::InvalidMessage(_)) => Fail::NotTls,
                None if e.kind() == std::io::ErrorKind::UnexpectedEof || e.kind() == std::io::ErrorKind::ConnectionReset || e.kind() == std::io::ErrorKind::ConnectionAborted => Fail::Cut,
                _ => Fail::Gone,
            });
        }
    }
    let raw = talk(StreamOwned::new(tls, tcp), request).map_err(|_| Fail::Gone)?;
    let seen = verifier.seen.lock().unwrap().clone().map_err(Fail::Cert)?;
    Ok((raw, seen))
}

/// Перший сертифікат із тексту PEM (так його віддає WebView2).
pub fn from_pem(pem: &str) -> Option<Vec<u8>> {
    use base64::Engine;
    let body = pem.split_once("-----BEGIN CERTIFICATE-----")?.1.split_once("-----END CERTIFICATE-----")?.0;
    base64::engine::general_purpose::STANDARD.decode(body.split_whitespace().collect::<String>()).ok()
}

#[cfg(any(target_os = "linux", test))]
pub fn to_pem(der: &[u8]) -> String {
    use base64::Engine;
    let text = base64::engine::general_purpose::STANDARD.encode(der);
    let lines: Vec<&str> = text.as_bytes().chunks(64).map(|l| std::str::from_utf8(l).unwrap_or_default()).collect();
    format!("-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n", lines.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    // Два корені й сертифікат першого, зроблені core/aihome_cc/web_tls.py; чинні від 2026-12-30, сертифікат — 390 діб.
    const CA: &str = include_str!("../testdata/ca.pem");
    const LEAF: &str = include_str!("../testdata/leaf.pem");
    const OTHER: &str = include_str!("../testdata/other-ca.pem");
    const DAY: u64 = 86400;
    const MADE: u64 = 1_798_632_000;

    fn at(day: u64) -> UnixTime {
        UnixTime::since_unix_epoch(Duration::from_secs(MADE + day * DAY))
    }

    #[test]
    fn only_the_remembered_root_is_trusted() {
        let (ca, leaf, other) = (from_pem(CA).unwrap(), from_pem(LEAF).unwrap(), from_pem(OTHER).unwrap());
        assert_eq!(check(&leaf, &ca, at(1)), Ok(()));
        assert_eq!(check(&leaf, &other, at(1)), Err(Bad::Key));
        assert_eq!(check(&other, &ca, at(1)), Err(Bad::Key));
        assert_eq!(check(b"junk", &ca, at(1)), Err(Bad::Key));
        assert_eq!(check(&leaf, b"", at(1)), Err(Bad::Key));
        assert_eq!(check(&leaf, &ca, at(400)), Err(Bad::Clock));
        assert_eq!(check(&leaf, &ca, UnixTime::since_unix_epoch(Duration::from_secs(MADE - 9 * DAY))), Err(Bad::Clock));
    }

    #[test]
    fn a_changed_byte_is_noticed() {
        let (ca, mut leaf) = (from_pem(CA).unwrap(), from_pem(LEAF).unwrap());
        let n = leaf.len();
        leaf[n / 2] ^= 1;
        assert!(check(&leaf, &ca, at(1)).is_err());
    }

    #[test]
    fn the_short_key_reads_like_in_the_server_window() {
        let s = short(&from_pem(CA).unwrap());
        assert_eq!(s, include_str!("../testdata/ca.key.txt").trim());
        assert_eq!(s.len(), 24);
        assert!(from_pem("nothing here").is_none());
        let ca = from_pem(CA).unwrap();
        assert_eq!(from_pem(&to_pem(&ca)), Some(ca.clone()));
        let full: String = Sha256::digest(&ca).iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(":");
        assert!(same(&ca, &full) && !same(&ca, "") && !same(&ca, &full[..59]));
    }

    #[test]
    fn an_older_server_without_tls_is_told_apart() {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = l.local_addr().unwrap();
        std::thread::spawn(move || {
            for s in l.incoming().take(2) {
                let mut s = s.unwrap();
                let mut b = [0u8; 2048];
                let _ = s.read(&mut b);
                let _ = s.write_all(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 0\r\n\r\n");
            }
        });
        assert!(matches!(secure(&addr, "home-pc", "x", None), Err(Fail::NotTls)));
        assert!(plain(&addr, "GET / HTTP/1.1\r\n\r\n").unwrap().starts_with(b"HTTP/1.1 400"));
    }
}
