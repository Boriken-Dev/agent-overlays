# Standard: dependencies and preferred crates

Base standard: applies to every crate. Index: [README.md](../README.md).
Version ranges, the lockfile and the MSRV are in `../../kb/RUST.md`.

Some problems are already solved, by a crate we maintain or by one the
ecosystem trusts. Use it. A second implementation is a second set of bugs to
find, and they are found one consumer at a time.

## What to reach for

| Need | Use | Not |
| --- | --- | --- |
| Values, a schema, or providers crossing a language or library boundary | `guatiao` (and `guatiao-serde`, `guatiao-intake`) | a hand-written C struct tree, a JSON string across the boundary, raw `libloading` |
| Settings a file, a person or a peer fills, or values crossing a wire: one description for parsing, validation, defaults and docs | `guatiao` with `derive` (`ToValue`, `FromValue`, `Schema`), read through `guatiao-serde`'s `text::{json,toml,yaml}` ([CONFIG.md](CONFIG.md), "Settings as data") | `#[serde]` attributes beside them, a hand-written JSON Schema, the struct declared again on the other side |
| A form for settings | `guatiao-intake`: `form_for`, `#[derive(Form)]` for sections and widgets | a form laid out by hand from the field list |
| An extension point (handlers, providers, plugins) and loading its extensions | `guatiao` kinds, with `load` and a `guatiao-source-*` per language ([PLUGINS.md](../specialized/PLUGINS.md)) | `libloading` plus a hand-written entry symbol and registry; a Rust trait object across a library boundary |
| A channel of whole messages over a stream, its framing, or a stream adapter (memory, stdio, TCP) | `coqui-transport`: `Channel`, `StreamChannel::builder(codec)`, `frame::LengthPrefix`, `Split`, `Duplex`, modules `memory`, `stdio`, `tcp` | a channel, a length prefix or a reader thread written per transport crate |
| A link between two of our own programs, or to our apps and browsers: pairing, proof of a key, named streams, an event stream | `cabuya`, which carries it over WebTransport, QUIC, a socket or a WebSocket by what both ends can do; values on it in guatiao's wire format | an HTTP + JSON API between our own pieces, an event stream fixed to WebSocket, a second pairing or framing |
| An address in text: a connection string, the URI of a file or a folder | `guamo`: `ConnectionString`, read by the rules of its kind (`Dialect`), its secrets hidden when shown and taken out when saved, its options checked by a guatiao schema with the feature `guatiao`; `Uri` for a file or a folder. A scheme always, which alone picks the kind. For a web address that is requested, `url` | cutting at `://`, `@` or `?` by hand, hiding a password with a pattern, a check of `..` on text not decoded, a guess of the kind where there is no scheme |
| A configuration file | `anycfg` (layered files, any serde format), the type described by guatiao ([CONFIG.md](CONFIG.md)) | a reader per format, a settings file of our own beside the configuration |
| Data a program keeps: records, keys, secrets' references, state | `coqui-db` (SQLite and PostgreSQL behind one API, schema migrations), a column per field | a `keys.json` or `passwords.json` beside the configuration, a JSON blob in a column, a store per backend |
| A command line | `clap` with the derive API ([APPLICATION.md](../specialized/APPLICATION.md)) | a hand-written parser over `std::env::args`, `argh`, `pico-args` |
| Serialisation | `serde` | hand-written visitors over a format crate's tree |
| JSON, TOML (keeping a user's file and comments: `toml_edit`), YAML | `serde_json`, `toml`, `serde-saphyr` | `serde_yaml` (unmaintained) |
| Error boilerplate | `thiserror`, where the crate takes dependencies | `anyhow` in a library signature |
| Diagnostics | `tracing`; `tracing-subscriber` in the binary only | `println!`/`eprintln!` gated by a variable; `env_logger` in a library |
| Async runtime and server | `tokio` (only the features used), `axum` | a second runtime in the same binary |
| Blocking HTTP client | `ureq` | an async client wrapped in `block_on` |
| TLS | `rustls` with the `ring` provider | `openssl` where `rustls` will do |
| Hashes, password hashing | the RustCrypto crates: `sha2`, `argon2` | a hand-written primitive, ever |
| Constant-time comparison | `subtle` (`ConstantTimeEq`); it answers at once for slices of unequal length, so where the length is secret compare fixed-length digests of both sides | a hand-written `constant_time_eq` |
| Dates, times, RFC 3339 | `time` (`OffsetDateTime`, `format_description::well_known::Rfc3339`, features `parsing`, `formatting`): one date crate per build, and it is already in each of ours (**house**) | civil-date arithmetic by hand; `jiff` beside it |
| Base64 | `base64` (`engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD}`) | a hand encoder over a 64-character table |
| Hex | `data-encoding` (`HEXLOWER`, `HEXLOWER_PERMISSIVE`), already beneath `coqui-peer` | a `hex(bytes)` helper per crate |
| IP networks, CIDR | `coqui-net-acl` (`IpNet`: `FromStr`, `contains`, IPv4-mapped addresses) | parsing and masking prefixes by hand |
| Sockets with options `std` lacks | `socket2` | `libc` calls written here |
| Reading an executable's headers | `object` | parsing PE, ELF or Mach-O by hand |

**If you are about to write one of these, or notice you already have, stop
and use the crate.** An existing local copy is replaced and deleted, not kept
beside it. A hash or a parser backing a trust decision is the thing to borrow
first, not the thing a zero-dependency goal excuses
(`../../kb/RUST.md`, "Don't hand-roll").

## Formats, links and stores are not ours to write

Our own pieces already share one way to describe a value (guatiao), one way
to read configuration (anycfg), one way to keep data (coqui-db), one link
(cabuya) and, for apps, one framework (caney, with guatiao's Dart binding and
forms). Writing around them is scope creep: it adds a format, a conversion and
a code path to keep, and it is slower.

- **No format code of our own.** A `json!` literal, a hand-built map, a
  `to_string` of JSON passed along, a parser of a file we also write: each is
  a second description of a type that guatiao or serde already describes.
  Code that names a format exists only where outside code demands that
  format (a third party's API, a file another program reads).
- **No double conversions.** A value goes from its type to the wire and back,
  once: not type to JSON text to `Value` to type, nor through an HTTP body
  between two of our own processes.
- **JSON, YAML or TOML is something a client may ask for, never what our
  pieces require.** A public API may offer them (chosen by `Accept`); our
  own links carry guatiao's wire format over cabuya.
- **The transport is chosen, not hardcoded.** An event stream or a channel
  goes over cabuya, which picks WebTransport, QUIC, a socket or a WebSocket
  by availability; never a WebSocket because it was first to hand.
- **Configuration is the configuration file and data is the database.** No
  side file for keys, passwords or state; a secret is a reference to the
  secret store, kept in one of those two.
- **The database has columns.** A record's fields are columns of their own
  types; a JSON column is for a document whose shape is not ours.
- **Say what the limit is, not which backend has it.** "this database takes
  one client at a time", not "use PostgreSQL": another backend may lift it.
- **Measure before adding a step.** A copy, a conversion or a round trip
  added to a path that runs per item, per message or per request needs a
  reason it is worth its cost.

- **A provider's or plugin's settings come from the configuration file**,
  through a typed settings type (`config = T`, `T` described by guatiao),
  validated and redacted against its schema. Never environment variables,
  never a provider with no settings type.

A review that finds one of these records it as a finding, and the fix
removes the second path rather than wrapping it.

### Look the item up before writing it

Knowing the rule is not enough; the item has to be found. Before writing a
helper, a protocol, a store method, a configuration reader or an HTTP call,
open the library's own `AGENTS.md` header at the revision the project pins
(`git -C <checkout> show <rev>:AGENTS.md`) and use the item it names. Each row
below was written by hand in one of our projects at least once.

| Need | Item | Not |
| --- | --- | --- |
| a record kept in a database | typed columns; a wire value only for a shape that is open, in one step: `guatiao::wire::to_bytes_of`, `decode_as` | a whole-record blob beside copied columns; `to_value` then `to_bytes` |
| a job queue: claim, renew, release | `coqui_db::Claims` (`claim_with`, `renew`, `release`; `SKIP LOCKED`, `LIMIT`) | a `SELECT` of the whole queue |
| a leader or a named lease | `coqui_db::Leases`, with `term` for fencing | a leases table of our own |
| a schema change | `coqui_db::SchemaBuilder::step` | `pragma_table_info` and a hand `ALTER` |
| a database location | `coqui_db::Location::{parse, sqlite_path, redacted, dialect}` | stripping `sqlite:` by hand |
| several connections | one `coqui_db::Database` with `pool_size`, its `Settings` a section of the configuration | a store per role behind a `Mutex` |
| events between processes sharing a database | `Transaction::notify`, `Database::listen` | polling |
| reading the configuration file | `anycfg` with `guatiao_serde::anycfg::register` | codecs registered by hand |
| checking settings against a schema | `guatiao::validate_map(schema, &values)` | reading `properties` by hand |
| answering stored settings | `guatiao::schema::redact(schema, &value, "***")` | answering them as kept |
| a word list that may grow | a unit enum with one `#[map(other)]` variant | `String` and a module of constants |
| defaults and bounds | one struct-level `#[map(default)]`, `#[schema(minimum, maximum)]`, `NonZeroU32` | a default per field, `.max(1)` patches |
| an item or options passed to a slot | the typed value, or `&Value` | a `&Map` cloned and converted again |
| dates and times | `guatiao::value::time` (`Date::try_new`, `Span`, `Timestamp::try_from(SystemTime)`) | calendar arithmetic of our own |
| random identifiers, constant-time comparison | `coqui_access_kit::secret::{identifier, same, generate}` | hex, randomness and comparison of our own |
| keys, accounts, grants | coqui-access providers over a table in the project's database | files; a second account check |
| sign-in rules | `coqui-access-signin` (`SignInRules`) | rules of our own |
| an outbound HTTP request | `coqui_syshttp::agent()` (the system's proxy and trust store) | `ureq::get` with bundled roots |
| a TLS connection that is not HTTP (a console, VNC, a mail or directory server) | `coqui_syshttp::stream::Dialer` (feature `stream`): the system's proxy, one deadline | `tokio-rustls` over a socket of our own |
| whom to trust, asking a person about a certificate, one accepted certificate | `coqui_sslcontext::{Trust, Tls}`, `Tls::look`: the system's store by default | `webpki-roots`, a `ServerCertVerifier` of our own |
| a link between our programs, or to an app | `cabuya` over `coqui-transport-web` (WebTransport, WebSocket fallback), guatiao wire values on named streams | WebSocket routes of a web framework, HTTP and JSON between our own programs |
| HTTP answers for outside clients | one negotiation: wire, JSON, YAML chosen by `Accept` | `json!` answers, rendering then parsing again |
| a helper program and its messages | `coqui_transport::process` (`Process`, `Control::end`, standard error drained), `frame::LengthPrefix` | `std::process::Command` and framing of our own |
| app screens and settings forms | caney, with guatiao-intake (`provider_form`, `for_schema`, `layout`) and guatiao's Dart binding | form schemas of our own |
| code several providers share | one crate the project keeps for it | copies across providers; a provider depending on another |

Superseded, never used: `coqui-value`, `coqui-schema` (now guatiao),
`coqui-web` (now `coqui-transport-web`). When the library lacks the item,
record that in the library's own queue and add it there
("When the preferred crate falls short").

## Before adding one

- **Check whether it is already in the build**: `cargo tree -i <crate>` and
  the lockfile. A transitive dependency already compiled costs nothing to
  name.
- **Pick the crate a reputable maintainer group publishes** (rust-lang,
  dtolnay, tokio-rs, RustCrypto, rustls) over a newer one with the same API.
- **`default-features = false`**, then name the features used. A dependency's
  defaults are its author's guess about your build.
- **A pre-1.0 or `alpha` crate needs a reason** written beside it in the
  manifest.
- **Every dependency in a workspace is declared once**, in
  `[workspace.dependencies]`, with a comment saying what it is for; members
  take it with `<name>.workspace = true`. (**house**)

## When not to

The preference yields only to a recorded decision or an overriding reason:

- the crate is one the preferred crate depends on, so using it would be a
  cycle;
- the crate must build with no dependency at all, and the need is not a
  security primitive;
- the preferred crate cannot do the job, and the gap is specific to this
  crate.

Record the exception in the project's `.agents/AGENTS.md`. Liking another
crate better, or the code being short to write by hand, is not a reason.

## When the preferred crate falls short

A capability that is general and missing from a crate we maintain is added
there, then used from there: a request to the upstream project, not a
private copy with a note to move it later. A gap specific to one consumer
stays in that consumer.
