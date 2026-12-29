# Shared repository tools

`repo/tools/` holds files a repository copies verbatim into its own `tools/`:

| File | What it does |
| --- | --- |
| `build.py` | The deps branch (vendored crates, pub packages, CDN files), the archive and binary scan, the SDK lock, offline and release builds, container builds from the deps branch, Flutter helpers |
| `public_api.py` | Checks or rewrites the public API snapshots of Rust crates |
| `apk.py` | Checks a built Android APK: forbidden strings, permissions, ABIs, required libraries |

Each is standard library only, Python 3.11.0 or later, and is configured by one file, `tools/build.cfg` (TOML). A section
the file leaves out is off. Flags are documented by `build.py --help` and `build.py help`; every `build.cfg` key with its
default is printed by `build.py help config`, and a key that is not in that table is refused with its path.

## Adopting

1. Make the first copy from a checkout of this repository, naming the repository to copy into:
   `python overlays/release/repo/tools/build.py --root REPO self update COMMIT --from CHECKOUT`. `COMMIT` is the commit of
   this repository to copy from (a branch or tag works too); without `--from` the files are downloaded from GitHub.
2. Write `tools/build.cfg`. `[tools] files = ["build.py"]` is the default; list every shared file the repository copies
   (`"public_api.py"`, `"apk.py"`).
3. Run `python tools/build.py self check`. CI runs the same command.

## Keeping the copy equal

Line 3 of every shared file is `# From Boriken-Dev/agent-overlays, overlays/release/repo/tools/FILE, at commit COMMIT.`; in
this repository `COMMIT` is the word `SOURCE`, since a commit cannot hold its own hash. `self check` downloads each listed
file at the commit its line 3 names, puts `SOURCE` back and compares bytes. It fails on a difference, on a listed file that
is missing, on a file with the header that is not listed, and on copies naming different commits.

`self update REV` writes every listed file at `REV` and runs the check. A shared file is edited here, never in a copy: a
copy that must change is changed in this repository and updated.

## The deps branch (`deps`, `scan`)

`deps` keeps an orphan branch (default `deps`) equal to `Cargo.lock`: `crates/` is a cargo vendor directory with one
`NAME-VERSION/` per package, from crates.io or git, each with a `.cargo-checksum.json`. Tests, examples, benchmarks,
fixtures, `doc`, `docs`, `ci` and dot-directories are left out, and so are container files (`Containerfile`, `Dockerfile*`,
`.dockerignore`, compose files) and, at a package's top, developer scripts (`*.sh`, `*.bat`, `*.cmd`, `*.ps1`) and tool
dotfiles (`.editorconfig`, `.travis.yml`, `justfile`, `flake.nix`, ...); a file a kept Rust source names by path stays (any
path-like string literal of a `.rs` file, relative to that file or to the package: `include_str!("../docs/x.md")`,
`concat!(env!("CARGO_MANIFEST_DIR"), "/docs/x.md")`, a macro argument, a path `build.rs` reads; a literal that ends in `/`
is the front of a path the source finishes at compile time, `concat!("../doc/", $name, ".md")`, and keeps every file below
that directory), and
`deps sync` re-writes a package already on the branch that holds a file these rules now leave out; each package's
`.cargo-checksum.json` also lists `dropped`, every file of the package that was left out, and `deps check` (deep, or `--ref`)
fails on a listed file the rules now keep or a source names; a package without the list gets a note and is re-written by
the next `deps sync`; a binary a build reads is written as hex or as an array literal; the markers of a
PEM private key are defanged; nothing an archive scanner would refuse stays. `manifest.json` records the format, the source
commit and the SHA-256 of `Cargo.lock`, and the checks read it.

- **Several vendor folders.** `[[deps.vendor]]` lists one folder per lock, since two locks may need two sources of one
  package (another git revision of a crate) and a folder is never shared. `folder` is one path segment; exactly one of
  `lock` (a `Cargo.lock` of the repository) and `item` (an SDK-lock row `GROUP NAME` naming a crate that `cargo install
  --locked` builds: its lock is the `Cargo.lock` packaged in `FOLDER/NAME-VERSION/`, and the row's SHA-256 is the `.crate`
  file's `cksum` from the crates.io index, which `deps sync` needs and `deps check` only notes when it is `-`) is given;
  `bin` is the binary an item installs (default the row's name). The first table is the primary vendor, the one `deps use`,
  `offline plan` and `release build --offline` take, and `[deps] cargo_lock` is unused once a list exists; without a list
  there is one vendor, `crates`, over `cargo_lock`. `deps sync` and `deps check` cover every vendor, `deps refresh` always
  does, and `--vendor FOLDER` on `sync`, `check`, `use` and `offline plan` picks one (`--cargo-lock` then replaces that
  vendor's lock; an item vendor refuses it). A problem names its folder: `crates-web_noise/js-sys-0.3.105: missing, Cargo.lock
  names it`, and `deps check` ends with `ok: FOLDER N crates, M git sources cover LOCK` for each.
- **`manifest.json`, formats 1 and 2.** Without `[[deps.vendor]]` it is format 1 as always (`cargoLockSha256`, `crates`,
  `gitSources`). With vendors it is format 2: `vendors` maps each folder to `{lock | item, lockSha256, crates, gitSources}`
  beside the `pub` and `cdn` sections. The tool owns only `format`, `sourceCommit`, `cargoLockSha256`, `crates`,
  `gitSources`, `vendors`, `pub`, `cdn` and `trees`; every other top-level key another writer put there is kept, and an owned
  section that is turned off disappears at the next sync. A format-2 manifest that does not record a configured vendor gives
  a note, never a problem; any other format is a problem.

- Run `deps init` once, then `deps refresh` on a clean main: it syncs, commits on the deps branch, rewrites `[[deps.repin]]`
  files to the new commit, then commits the `[deps] pin` row of an SDK lock on main and checks the result. Push the deps
  branch first, then main. Refresh runs locally and commits as whoever `git config` names; CI only checks.
- `deps check --ref COMMIT` holds a commit of the repository (fetched with `git fetch --depth 1 origin COMMIT`) to the lock and
  to the scanner: symlinks, `.git` paths and refused kinds are named. `--quick` reads package metadata only, as `deps use` does.
- **A whole repository tree.** `[[deps.tree]]` (`name`, `repo`, `pin`, `path`, `license`, `url`) carries one commit of a
  GitHub repository whole and unmodified under `path` on the deps branch, for a library whose licence allows it only in its
  original form. `pin` is a JSON file of this repository with a 40-hex `commit` and `files`, the SHA-256 of every file of the
  tree (its other keys are the repository's own, such as a carried subset, and are kept). `deps sync` leaves a file that
  already matches, otherwise fetches the archive of the commit once (`url`, default codeload.github.com), holds it in
  memory, refuses anything but regular files with a path inside the tree, requires its files to be exactly the pin's with the
  pin's hashes, and writes them as they are (no trimming, no line-ending change); files under `path` the pin does not name
  are removed. A file the scanner would refuse stops the sync, naming its path and kind, unless `[deps] allow` lets that
  kind through that path; nothing is dropped silently. The CDN step leaves every tree's `path` alone, and the tree step
  touches nothing outside it. `deps check` (the checkout and `--ref`) names a missing, changed or extra file (`--quick`
  skips the hash), a `license` the pin does not name, and a manifest entry at another commit, and notes a manifest that
  records no `trees.NAME`. `manifest.json` gets `trees: {NAME: {repository, commit, path, files: [{path, sha256, bytes}]}}`.
  `deps tree-pin NAME COMMIT` fetches the archive at a 40-hex commit (a branch name is refused, so a pin never floats) and
  rewrites the pin file's `commit` and `files`, keeping its other keys and their order (LF, `indent=1`).
- `deps use` writes a cargo home outside the repository that replaces every source by the checkout's `crates/`;
  `--repo-config` also writes `.cargo/config.toml`, `--json` prints the result for a script (one vendor: the first, or
  `--vendor`).
- `deps subset PKG... --out DIR` writes what builds some workspace members with no network, and nothing only the others
  need, so a site whose mirror is limited can build one of them; it prints the `cargo --config .subset/config.toml ...
  build --locked --offline -p PKG` line to run there. `--features` (`NAME` or `PKG/NAME`), `--no-default-features` and
  `--target` are as cargo's. `DIR/Cargo.toml` is a side workspace that depends on the members by path, so they keep
  inheriting from their real workspace (cargo refuses to list them as members of another), with the `[patch]` entries
  they take, the profiles and the resolver; cargo trims `Cargo.lock` from the deps checkout, which is checked against the
  trimmed lock alone, and `DIR/.subset/crates` holds its crates. Every crate of that lock is there, whatever the target:
  `--locked --offline` needs the manifest of each, even one only another system compiles. `DIR` is outside the
  repository, and empty or written by this command; it is left alone when it holds another file or a changed one (cargo's
  `target` and lock files excepted). Cargo warns that a member without a library is an `invalid dependency`; its binaries
  are built all the same.
  - `--dev` adds dev-dependencies. Cargo tests a package only as a workspace member, so `DIR` is then a copy of the
    tracked files (their working-tree content) whose root manifest lists the chosen members and those they reach by path,
    without the folders of the other members that no kept source or manifest names. Make it again after a source change.
    Real members are locked with every feature and dev-dependency of theirs, so the mirror holds those too.
  - A script imports `build.py` and calls `subset_workspace(root, packages, out, ...)`; its docstring says what it takes
    and returns.
- The checkout is found by `--deps`, then the variables `[deps] checkout_env` lists in order (the first that is set; for a
  repository whose scripts, build scripts and gates already read another name), `$BUILD_DEPS`, `[deps] checkout`, else the
  worktree `REPO-deps` beside the main checkout (also from a linked worktree). When that folder is missing, `deps path` takes
  the worktree that has the deps branch checked out, else adds `REPO-deps` on a local `deps` branch that tracks `origin/deps`,
  made or fast-forwarded; a branch with commits of its own is left as it is. A checkout on that branch is fast-forwarded to
  `origin/deps` when git can do it without losing anything, and a detached one is moved to its tip. Every command that needs
  the checkout (`deps`, `offline`, `sdk install --deps`) finds it this way. `deps refresh` needs it on a branch.
- A mirror of crates.io is `[deps] crates_url` or `$BUILD_CRATES_URL`.
- `scan [REF...|--all-refs|--tree DIR]` prints what is refused and `PASS|FAIL: N flagged, M paths scanned`. It is strict: a
  file that is not text or a known image or font is flagged, including `wasm`, `pdf`, `sqlite` and unrecognised binaries.
  `[deps] allow` lets one kind through one path pattern (`"cdn/www.gstatic.com/flutter-canvaskit/*:wasm"`). `--tree DIR`
  skips the top-level `.git` of `DIR`, a directory in a clone and a `gitdir:` pointer file in a linked worktree, which is
  what `deps path` makes; a `.git` anywhere deeper is still flagged.
  Text that is not UTF-8 (ISO-8859-1, Windows-1252, or UTF-8 with a stray such byte) passes and prints
  `NOTE text, not UTF-8`, as `file` calls it text: no NUL, no control character but tab, LF, FF and CR, and at most 10% of
  its bytes from 0x80 up. A private key in it is still refused; UTF-16 and anything with NULs is still a binary.

## Flutter (`[deps.pub]`, `[deps.cdn]`, `offline`, `flutter`)

A section the configuration leaves out is off.

- `[deps.pub] lock = "app/pubspec.lock"` puts the Dart packages on the deps branch: `deps sync --pub-cache DIR` copies the
  hosted packages and their hashes (`pub/hosted/HOST/NAME-VERSION`, `pub/hosted-hashes/`) and, with `git = "checkout"`, each git
  package's own folder of its checkout, the lock's `path` (`pub/git/REPO-REVISION/PATH/`, no `.git`, nothing else of the
  repository; a package at the root takes the whole checkout); with `git = "record"` git packages are only listed in
  `manifest.json`. Only packages the lock names are copied, and with `[flutter] tools_lock` set the packages of that lock too
  (the union of the two, so a refresh keeps what Flutter's own tool needs and `deps check` requires them; a repository with no
  `tools_lock` is unchanged). The `drop` directories (default `test`, `tests`, `example`,
  `examples`, `benchmark`, `benchmarks`, `doc`, `docs`, `.github`) and every file the scanner would refuse are left out and
  listed in the manifest. `require` names packages that must be present whatever pub resolves. `deps check` fails on any
  hosted or git package the lock names that the branch lacks.
- `lock` also takes a list, for a repository with several apps:
  `lock = ["app/pubspec.lock", "cli/pubspec.lock"]`. The branch carries the packages of all of them, once each, and two
  versions of one package are two packages, both carried. Every listed file must exist. `deps check` names the lock that
  names what is missing, `require` is met by any of them, and `offline plan` holds each lock's hashes to the branch and
  seeds one pub cache from which `pub get --offline --enforce-lockfile` works for each app. `--pubspec-lock FILE`
  replaces the whole list, and may be given more than once.
- `[deps.cdn] index = "app/tool/cdn_files.json"` (`{"files": [{"host", "path", "sha256"}]}`) fills `cdn/HOST/PATH`, each file
  verified against its hash; `hosts` limits the index to some hosts.
- `[deps.engine] folder = "engine"` puts the pinned engine's release on the deps branch (off while `folder` is empty):
  `deps sync` reads the release `[flutter] engine_release` names for the `engine_item` row's revision and writes
  `engine/REVISION/` with a `MANIFEST.txt` and each asset under its asset name, every file checked against the manifest's size
  and SHA-256 before it is kept (a file already there with its hash is not fetched again). The release is the artifact set
  `flutter precache` asks for (the Dart SDKs, each platform's artifacts and embedder, `sky_engine`, the web SDK, the material
  fonts, the Gradle wrapper); `include` (globs over the manifest paths, empty: all) carries only some, and the branch's
  `MANIFEST.txt` then lists only those. One engine at a time: another revision's folder is removed. The assets are archives, so
  `[deps] allow` must let them through (`engine/*:zip`, `engine/*:gzip`), or the sync refuses them naming the entry to add.
  `deps check` (also `--ref`) fails on the manifest missing for the pinned revision, a listed file missing (`--quick`) or not
  its hash, and a file the manifest does not list; `manifest.json` records `engine`. `sdk install --deps DIR` then reads
  `DIR/engine/REVISION/` instead of the release, with no network request (a file that is not its manifest's refuses the
  install); a deps checkout without the folder, or none, says so and reads the release as before.
- `offline plan [--json]` checks the deps checkout against each `pubspec.lock` and `Cargo.lock`, seeds a pub cache below
  `target/offline-pub-cache` (git packages the branch only records come from the user's pub cache, which is only read) and
  writes the cargo home, or prints why a build must go online. For a git package of `git = "checkout"` it writes what pub
  needs to take the checkout without the network: `.git/pub-packages` lists each folder of the checkout that holds a
  `pubspec.yaml` (`.` for its root; rewritten on every run, so it names only the folders the branch holds), and `git/cache/REPO-SHA1` (the SHA-1 of the package's URL) is a
  bare repository in which the locked revision resolves, through `refs/replace/REV`, to an empty commit; an existing one
  is kept. Without them `flutter pub get --offline` clones from the network.
- `offline env [--json]` runs the plan and prints the variables an offline build runs under, as `KEY=VALUE` lines or a JSON
  object (with `cache` and `cargo_home`): `PUB_CACHE`, `CARGO_HOME`, `CARGO_NET_OFFLINE=true`,
  `FLUTTER_SUPPRESS_ANALYTICS=true`, `DART_SUPPRESS_ANALYTICS=true` and `FLUTTER_STORAGE_BASE_URL` (the process's own value
  when set, else `[offline] storage_url`, default `http://127.0.0.1:9`, which nothing answers so a build that reaches for
  Google's storage fails; empty: not set). `[offline.env]` adds variables after those, and an empty value removes one.
  `offline run [plan flags] -- COMMAND ...` runs the plan, then the command in the current directory under those
  variables, and exits with its code; when offline is not possible it prints why, runs nothing and exits 1. Both take the
  plan's flags (`--deps`, `--vendor`, `--cargo-lock`, `--pubspec-lock`, `--pub-cache`, `--out`). A command that is `cargo`
  (optionally `cargo +TOOLCHAIN`) also gets `--config CARGO_HOME/config.toml`, which outranks the `.cargo/config.toml` of an
  ancestor directory (such as `~/.cargo/config.toml` for a repository under the home); a program that runs cargo itself
  (`flutter`, a script) is left to the `CARGO_HOME` variable alone. A repository that wants
  the network does not call `offline run`; there is no flag to turn it off.
- `flutter junctions` recreates the Windows plugin links `flutter build windows` needs, as directory junctions that need no
  Developer Mode; `flutter precache-check` compares a Flutter checkout's version, engine stamp and Dart with the SDK lock rows
  named in `[flutter]`.
- `[flutter] commit_items` (rows `GROUP NAME`, for example the mirror's `app flutter` and the upstream commit it mirrors,
  `app flutter-upstream`) makes `precache-check` also require `git rev-parse HEAD` to be the version of one of them; empty
  leaves the commit unchecked. `precache-check --platform web,windows,linux,macos` also requires each platform's files under
  `bin/cache`: `flutter_web_sdk`, `artifacts/engine/windows-ARCH`, `artifacts/engine/linux-ARCH` and
  `artifacts/engine/darwin-x64` (`ARCH` is `x64` or `arm64`, this machine's), one line for each that is missing.
  With `web`, a Flutter that names its own web SDK (`bin/internal/flutter_web_sdk.version`) also needs
  `bin/cache/flutter_web_sdk.stamp` to say the same, or the folder holds an older web SDK: the check fails naming both
  values, and `flutter precache --web` in that checkout downloads the named one. A Flutter without the file is checked by
  the folder alone. `sdk install` looks at the folder only.
- `[flutter.fonts]` (off while `host` is empty) is the Flutter web engine's fallback fonts: they are the `[deps.cdn]` index
  entries of `host` whose path starts with `prefix` (default `/s/`), the font's own path being the rest, so `deps sync`
  mirrors them like any CDN file. `flutter fonts-check [--flutter-root DIR]` fails unless the set of paths the engine's
  `engine_data` file names (read with `pattern`, one group, multi-line) equals the index's, naming the counts and the first
  unlisted and first unrequested path. `flutter fonts-install DIST [--deps DIR]` copies each font from
  `DEPS/cdn/HOST/PREFIX/PATH` to `DIST/install_dir/PATH` (default `assets/fonts/fallback`), verifying the index's SHA-256,
  and fails naming up to three missing or changed files; it never fetches. Rewriting the index after a Flutter upgrade
  stays the repository's. Without a `host` both commands exit 2 with `[flutter.fonts] host is not set`.
- `sdk install` takes the Flutter SDK's engine cache from an image, never from Google's storage. `[flutter] sdk_item` names
  the git row that is the SDK: its clone is checked out with `git checkout -B BRANCH COMMIT` (`branch`, default `main`, since
  Flutter names its channel from it) and its tags are fetched. `engine_image` names an image (`REGISTRY/NAME:TAG`) whose
  file system holds a precached Flutter SDK, and `engine_image_path` the folder of its cache in the image (default
  `bin/cache`; for an image with the SDK at `/opt/flutter`, `opt/flutter/bin/cache`); `engine_image_platform` (empty: linux and
  this machine's architecture) picks the image of an index. When the stamp `bin/cache/engine.stamp` or a `precache`
  platform's folder is missing, build.py runs the `oci pull` below for that folder and copies it into the checkout's
  `bin/cache`: no `flutter precache` runs, the address flutter is given holds nothing, and an image that lacks a platform's
  files stops the install naming them. An image holds the binaries of one platform, so `engine_image` is either a string, which
  serves every `linux-*` platform, or a table by platform (`engine_image = { windows-x64 = "...", linux-x64 = "...",
  linux-arm64 = "..." }`), and `engine_image_path` likewise (a string, or a table; a platform with no path takes `bin/cache`).
  The OS/ARCH taken from the image's index is the install platform's (`windows-x64` is `windows/amd64`) unless
  `engine_image_platform` says otherwise. A platform with no image stops the install naming it unless `engine_release` is named, which is then used.
  `engine_image` wins when both apply. One image may serve several platforms of one OS: `ghcr.io/boriken-dev/flutter-cache-windows`
  is an index of files-only images (`bin/cache` with the Windows engine, the Dart SDK and the web SDK, made natively on a runner of
  each architecture, so ARM64 has one although Windows containers do not run there), at the same path as `flutter-windows`.
- `engine_release` is the older, explicit alternative to an image and is no longer how a repository should get the engine:
  the URL of a plain directory of the engine's release,
  with `{engine}` replaced by the `engine_item` row's version (`https://github.com/OWNER/flutter/releases/download/engine-{engine}`):
  it holds `MANIFEST.txt` (`path TAB sha256 TAB size TAB asset`, `#` comments) and the assets. When the stamp
  `bin/cache/engine.stamp` or a `precache` platform's folder (default `["web"]`) is missing, build.py fetches each asset into
  `PREFIX/flutter-artifacts/PATH` (a file already there with the manifest's size and SHA-256 is kept, a download that is not
  what the manifest says is refused), serves that tree on `127.0.0.1` itself, and runs `flutter config --no-analytics
  --no-cli-animations`, `flutter precache --web ...` and `flutter --version` under `FLUTTER_STORAGE_BASE_URL` pointing at it,
  `FLUTTER_GIT_URL` the row's URL, `FLUTTER_ROOT`, `CI=true`, `TAR_OPTIONS=--no-same-owner` and both analytics variables. A
  request the release does not hold fails the install and is listed. With `engine_release` empty nothing is precached
  (`flutter precache  not configured ([flutter] engine_image or engine_release)`); nothing ever falls back to Google, and build.py runs no
  downloaded script. `sdk install --check` prints `flutter precache P  ok|missing` for each platform
  and `flutter tool  ok|not built`.
- `oci pull REF --out DIR [--platform OS/ARCH] [--path PATH ...] [--insecure]` writes files of a container image, with no
  docker, podman or skopeo and no repository configuration (it runs from any folder, on Windows, Linux and macOS, with the
  standard library alone). It follows the distribution protocol every registry speaks: the reference is read as docker reads it
  (`registry.example:5000/org/name:tag`, `name@sha256:...`, a bare name is Docker Hub's); the manifest is asked for with the
  OCI and Docker media types; a 401 with `WWW-Authenticate: Bearer realm,service,scope` is answered by asking the realm for a
  token, anonymously unless a login is found, and a Basic challenge with the login; an image index is narrowed to
  `--platform` (default: linux and this machine's architecture); the config and each layer are fetched by digest and every
  blob's SHA-256 is checked before it is read (a manifest named by digest is checked against its bytes). Layers are applied
  in order, gzip or plain tar, with whiteouts (`.wh.NAME`) and opaque directories (`.wh..wh..opq`) removing what lower layers
  wrote; a zstd layer is refused saying so. A Windows image (its config says `os` is `windows`) is read the way Windows
  containers store files: only the members under `Files/` are files, and the prefix is removed (`Files/Users/x` is `Users/x`);
  `Hives/` and anything else is ignored. A layer that is foreign or non-distributable (a media type with `foreign` or
  `nondistributable`, or a descriptor with `urls`) is held at another address: it is skipped with a note and never
  fetched. For `windows` the third part of `--platform` is an `os.version` prefix (`windows/amd64/10.0.20348`), and with
  none the index entry with the highest `os.version` is taken. Only the `--path`s (files or folders, as paths in the image; none: all of it) are
  written, each at its own path below DIR, and nothing outside DIR: a member that climbs out, a link that leaves, or a path
  through such a link is refused. Where a system cannot make a symbolic link it is reported and left out. A login comes from
  `BUILD_OCI_USER` and `BUILD_OCI_PASSWORD`, else the registry's entry (`auths`, `auth` base64 of `user:password`) in
  `$REGISTRY_AUTH_FILE`, `$XDG_RUNTIME_DIR/containers/auth.json`, `~/.config/containers/auth.json` or
  `$DOCKER_CONFIG/config.json` (`~/.docker/config.json`); a credential helper is never run and no login is ever printed.
  `HTTPS_PROXY` and `NO_PROXY` and the machine's certificate store apply as to build.py's other downloads. Example, the
  precached cache of a Flutter SDK image:

      python tools/build.py oci pull ghcr.io/OWNER/flutter-web:TAG --out cache-out --path opt/flutter/bin/cache

  leaves `cache-out/opt/flutter/bin/cache/` (the Dart SDK, the engine stamp, the web SDK), which is what `bin/cache` of a
  checkout of that Flutter holds.
- `sdk install` also builds Flutter's own tool ahead. Its launcher (`bin/internal/shared.{sh,bat}`) runs `dart pub upgrade` in
  `packages/flutter_tools` whenever `bin/cache/flutter_tools.snapshot` is missing or `flutter_tools.stamp` (the revision and
  `FLUTTER_TOOL_ARGS`) is stale, and no flag or variable makes that offline. So before any `flutter` command build.py runs the
  checkout's `update_engine_version` and `update_dart_sdk` scripts against the served tree (when the Dart SDK is not in
  place), then `dart pub get --offline` there and writes the snapshot (`--snapshot-kind=app-jit`) and
  the stamp the launcher would (quoted on Windows, as `shared.bat` writes it). Flutter commits no lock for its tool, so
  `[flutter] tools_lock` names one the repository carries (a `pubspec.lock` made by `flutter_tools`' own `pub get`, relative
  to the repository): it is copied into the checkout, pub runs with `--enforce-lockfile` over a cache
  `PREFIX/flutter-tools-pub-cache` filled from its packages, read from the deps checkout's `pub/hosted/` first and the
  machine's pub cache second (the install stops naming each one neither holds). With no `tools_lock` pub resolves from the
  machine's own pub cache, offline, to whatever versions it holds there. The first
  `flutter` command then dials nothing. `flutter precache-check` fails, naming the cause, when the snapshot or stamp is missing, the stamp's revision is not
  the checkout's HEAD, or `pubspec.yaml` is newer than `pubspec.lock`.

## The SDK lock (`sdk`)

`[sdk] lock` (default `tools/sdk.lock`) is the only file to trust for what a build is made with: one row per line,
`GROUP NAME VERSION OS-ARCH|any SHA256|- URL|-`, space separated, `#` for a comment, so a shell can read it without a parser. A
download has a hash, a git item (a URL ending in `.git`) is at a commit, a `system` row names what is only checked (its
version column is the group that needs it), and no version floats (`latest`, `stable`, `main`).

- `sdk check [--online] [--deps-ref REF]` lints the lock, covers the `[deps] pin` commit with `deps check --ref`, and compares
  every `[[sdk.agree]]` rule: a regular expression over a file of the repository (or of a git ref, `@pin` for the deps commit,
  `@deps` for `--deps-ref`) whose value must equal, prefix-match, set-match or be among the lock's rows (`match`). That is how
  `rust-version`, a pinned nightly in workflows, a container digest, `ARG`s in a Dockerfile or a requirements file are held to
  the lock. `--online` compares each download's hash with what its publisher says (rustup's `.sha256`, Node's
  `SHASUMS256.txt`, a GitHub release asset's `digest`). `expect` is a Python format string, so a slice works: a Containerfile's
  `ARG FLUTTER_IMAGE_TAG=` that is the first ten digits of a commit is held to the row with `expect = "{version:.10}"`.
- `sdk install [--groups a,b] [--prefix DIR] [--check] [--print-system] [--platform OS-ARCH] [--precache A,B]` installs the groups under one
  prefix (default `$BUILD_SDK_HOME`, else `~/.REPO-sdk`) and never touches the shell profile, PATH or the system, and never
  elevates: rustup without profile edits, each `rust` row as a toolchain (numeric versions with the `rust-component` and
  `rust-target` rows; a `nightly-DATE` without), `cargo-*` rows with `cargo install --locked`, archives unpacked member by
  member by version, git items cloned at their commit (`[[sdk.post]]` runs a command once in one), `venv` items from a hashed
  requirements file, the locked LLVM on Windows ARM64 only when no clang is found, `docker://` rows reported, and
  `env.sh`/`env.ps1` written (`[sdk.env]` and `[sdk] path` add variables and directories). Every download is verified against
  the lock before it is used. `--check` installs nothing and exits 1 when something is missing; `system` rows are only checked,
  and `--print-system` prints `[sdk.system] print` for the platform. `--precache A,B` replaces `[flutter] precache` for that
  call (what is precached and what `--check` holds the checkout to).
- Groups that name no `rust` row (`--groups app` alone) install their `cargo-*` rows and `[[deps.vendor]]` tools without the
  rust toolchain or rustup: cargo is the locked toolchain when this prefix's rustup already has a numeric `rust` row of the
  lock (any group), else the first `cargo` on `PATH` with `CARGO_HOME` set to the prefix's; with neither the install stops
  naming the tool, and `--check` only reports it missing.
- A `[[deps.vendor]]` item (a tool built from the crate on the deps branch) is installed with `cargo --config CONFIG install
  --offline --locked NAME --version V`, `CONFIG` being the cargo home `deps use` writes for its folder under the prefix; it
  needs the deps checkout (`--deps DIR`, else the usual lookup) and never falls back to the network: with none, `--check`
  says `needs a deps checkout` and the install stops. Each `rust-target` row of a numeric toolchain prints a line
  `rust-target TARGET (TOOLCHAIN)  ok|missing`; a missing target is named, and no build command ever adds one.

## Release builds (`release`)

`[release]` names the packages and targets; the next repository adds targets without code.

- `release matrix [--section binaries|universal|images]` prints the JSON a workflow's `fromJSON` reads: one source of truth for
  the runners (`[[release.target]] triple, runner`) and for the image architectures (`[release.image] archs`).
- `release build --target TRIPLE [--offline]` runs `cargo build --release --locked --target TRIPLE -p PACKAGE` for each
  `[[release.packages]]` entry (`--bin` and `--features` from it), with the target's `rustflags` and `env` (`{triple}` and
  `{triple_}` are replaced), packs `dist/NAME-VERSION-TRIPLE.tar.gz` (or `.zip`) with the binaries and the licence and readme
  files, and adds it to `dist/SHA256SUMS`. Archives carry no timestamps or owners, so the same inputs give the same bytes.
  `--offline` builds from the deps branch (`cargo --config` the cargo home `deps use` writes, `CARGO_NET_OFFLINE`).
- `release universal` joins the two built `[release.universal] macos` targets with `lipo` and checks `lipo -info` lists both.
- `release image --arch ARCH` runs `podman build` (or `docker`) on the native runner and saves an OCI archive
  (`podman save --format oci-archive`) as `dist/NAME-VERSION-image-ARCH.tar`. Nothing is pushed to a registry. `[release.image] from_deps = true` builds it as `container build` does (see "Container builds"), for a Containerfile made from the template.
- `release verify` checks with `file` that each Linux binary in `dist/` is statically linked.

A workflow runs `release matrix`, builds each target on its runner, and uploads `dist/`.

## Container builds (`container`, `.env`)

A repository with a deps branch builds in a container whose network is off: the SDK stage installs the toolchain online
from pinned bases, then `build` and `test` copy the deps branch in and run cargo with `--network=none`. The template is
`repo/packaging/container/Containerfile.rust` (stages `sdk`, `build`, `test`, `runtime`; a library deletes `runtime`);
`repo/.env.example` lists every key a repository can override. Copy both, replace the placeholders (`PACKAGE`, `BINARY`, the
digests, the workspace's directories), and hold the pins to the lock with `[[sdk.agree]]` rules:

```toml
[container]
base_item = "release rust-image"
runtime_item = "release debian-image"

[[sdk.agree]]
item = "release rust-image"
file = "packaging/container/Containerfile"
pattern = '^ARG BASE_IMAGE=docker\.io/library/rust:([^@\s]+)@sha256:[0-9a-f]{64}$'

[[sdk.agree]]
item = "release rust-image"
file = "packaging/container/Containerfile"
pattern = '^ARG BASE_IMAGE=docker\.io/library/rust:[^@\s]+@sha256:([0-9a-f]{64})$'
expect = "{sha256}"

[[sdk.agree]]
item = "release debian-image"
file = "packaging/container/Containerfile"
pattern = '^ARG RUNTIME_IMAGE=docker\.io/library/debian:([^@\s]+)@sha256:[0-9a-f]{64}$'

[[sdk.agree]]
item = "release debian-image"
file = "packaging/container/Containerfile"
pattern = '^ARG RUNTIME_IMAGE=docker\.io/library/debian:[^@\s]+@sha256:([0-9a-f]{64})$'
expect = "{sha256}"

[[sdk.agree]]
item = "core rust"
file = "packaging/container/Containerfile"
pattern = '^ARG RUST_VERSION=(\S+)$'
first = true

[[sdk.agree]]
item = "core rustup-init"
file = "packaging/container/Containerfile"
pattern = '^ARG RUSTUP_VERSION=(\S+)$'
first = true

[[sdk.agree]]
item = "core rustup-init"
file = "packaging/container/Containerfile"
pattern = '^ARG RUSTUP_INIT_SHA256_X86_64=([0-9a-f]{64})$'
platform = "linux-x64"
expect = "{sha256}"

[[sdk.agree]]
item = "core rustup-init"
file = "packaging/container/Containerfile"
pattern = '^ARG RUSTUP_INIT_SHA256_AARCH64=([0-9a-f]{64})$'
platform = "linux-arm64"
expect = "{sha256}"
```

- `container build [--target STAGE] [--tag T]` and `container test` read the settings (below), fetch the deps commit the lock's
  `deps crates` row names (from that row's URL, into `[container] work_dir`, checked against `Cargo.lock`), and run
  `ENGINE build --file F --target S --tag T [--platform P] --build-context deps=DIR --build-context ca=DIR --build-arg ... --label ... CONTEXT`.
  `container test` builds `[container] test_stage`. The deps checkout is a build context rather than a `COPY` of the repository,
  so no `.git`, no `target/` and no other branch enters the build. Docker and Podman take the same line: one `--build-arg` for
  each key, never `--build-arg-file`.
- `--print` prints the effective non-default settings first, then the deps checkout, then the command, fetching and running
  nothing; `--json` prints the same as JSON. Neither needs an engine. `[container] file`, `context` and `name` fall back to
  `[release.image]`.
- The image carries `org.opencontainers.image.revision` (the repository's `HEAD`), `build.py.deps-commit` and
  `build.py.non-default` (the names of the keys that differ from the lock, never their values).
- **The settings** are read, later wins, from `.env`, `.env.local`, the process environment (known keys only) and
  `--env KEY=VALUE`. `.env` and `.env.local` are ignored by git; `.env.example` is committed. A key that is not in the
  catalogue (`build.py help env`) is an error naming the file and line; an empty value clears a key. `sdk install` and
  `release build` read only the native keys (below) from the same files and leave the rest to `container`, so another tool's
  `.env` in the same directory breaks nothing there.
- Every key is a source or a location: mirrors for rustup (`RUSTUP_DIST_SERVER`, `RUSTUP_UPDATE_ROOT`,
  `RUSTUP_INIT_BASE_URL`) and the package archive (`APT_MIRROR`); `BASE_IMAGE` and `RUNTIME_IMAGE`, which need an
  `@sha256:` digest unless `ALLOW_UNPINNED_IMAGE=1`; `DEPS_DIR`, or `DEPS_GIT_URL` and `DEPS_REF` (a commit other than the
  lock's is read file by file against `Cargo.lock`); `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` and `EXTRA_CA_CERT` for the SDK
  stage only; `CONTAINER_ENGINE` and `CONTAINER_PLATFORM`. A version or a hash is overridden only as `RUSTUP_VERSION` with both
  `RUSTUP_INIT_SHA256_*` keys; the Containerfile checks rustup-init against its hash whatever mirror serves it.
- A key whose value carries credentials (a proxy, a mirror with a user) goes to the engine as `--build-arg KEY` with the
  value in the engine's environment: it is on no command line and in no output, and a URL printed anywhere has its user and
  password replaced.
- **Native keys** point a build on this machine at Visual Studio, the Windows SDK and clang, and are read by `sdk install`
  and `release build` (and reported, then ignored, by `container`). Each path is checked when it is read, and a wrong one
  fails naming the key and the layer it came from, before anything is installed or cargo runs:

  | Key | Names | Must hold | Used as |
  | --- | --- | --- | --- |
  | `VSINSTALLDIR` | Visual Studio or Build Tools root | `VC/` | set for cargo (the `cc` crate reads it); stands in for vswhere in `sdk install`'s component checks |
  | `VCTOOLSINSTALLDIR` | the MSVC toolset (`VC/Tools/MSVC/VERSION`) | `bin/`, `include/`, `lib/` | set for cargo |
  | `WINDOWSSDKDIR` | the Windows SDK root (`Windows Kits/10`) | `Include/`, `Lib/` | set for cargo; stands in for the default location in `sdk install`'s SDK check |
  | `WINDOWSSDKVERSION` | the SDK version, such as `10.0.26100.0` (a trailing backslash, as vcvars writes it, is fine) | `Lib/VERSION` under `WINDOWSSDKDIR` when both are set | set for cargo |
  | `LIBCLANG_PATH` | the directory of libclang | `libclang.*` | set for cargo (bindgen, clang-sys) |
  | `LLVM_DIR` | an LLVM installation | `bin/clang*` | its `bin` first on `PATH`; `sdk install` fetches no LLVM; `LIBCLANG_PATH` defaults to its `bin` when that holds libclang |
  | `SDK_HOME` | where `sdk install` puts things | a directory, or nothing yet | the prefix: `--prefix`, then `SDK_HOME`, then `$BUILD_SDK_HOME`, then `~/.REPO-sdk` |

  `sdk install` writes the set keys into `env.sh` and `env.ps1`; `release build` adds them to cargo's environment and prints
  `native: KEY=VALUE (where)` for each. A directory given as `VSINSTALLDIR` replaces vswhere, so `sdk install` cannot tell
  which components it has: the build then proves it. Nothing of Microsoft's is copied: the keys only point.
- **Cross building to Windows** from Linux: the template's optional `cross-sdk`, `cross` and `cross-out` stages build
  `x86_64-pc-windows-msvc` with clang-cl and lld-link against `MSVC_SPLAT_DIR`, an xwin-style splat (`crt/` and `sdk/`).
  The directory is the `msvc` build context (always passed, empty when unset) and the one `RUN` that links mounts it with
  `--mount=type=bind,from=msvc,target=/mnt/msvc,readonly`, so no layer of any image holds a file of it, and the key is never
  a build argument. A splat is made from Microsoft's files under Microsoft's terms: read them before making or sharing one.
  A repository without a Windows binary deletes the three stages. `container build --target cross-out` builds it; a build
  with no splat stops on a line that says `MSVC_SPLAT_DIR is not set`.
- Nothing proprietary goes in an image: Microsoft's compilers and SDK files are never baked in or committed.

## `public_api.py` and `apk.py`

Both read their own table of `tools/build.cfg`, carry the same three header lines as `build.py`, and are kept equal to the
overlay's by `self check` once they are in `[tools] files`. An unknown key in their table is refused with its path.

- `public_api.py check|update` replaces a script that runs `cargo +TOOLCHAIN public-api` and compares its output with
  checked-in snapshots. `[public_api]`: `packages`; `toolchain`, or `sdk = "api rust"` to take it from the SDK lock; `layout =
  "dir"` (`PATH/PACKAGE.txt` for each package, default `tools/public-api`) or `"file"` (one `tools/public-api.txt`);
  `args`; `cargo`. `check` also names a snapshot no listed package owns.
- `apk.py check APK...` inspects a built Android APK, the artifact that ships rather than its inputs. `[apk]`: `forbid`
  (patterns no entry may match, each with a `control_base64` sample the pattern must match: a check whose planted control is
  not found exits 2 instead of passing, and a hit is reported by its place, never its text), `allow_flag` (a flag that
  reports hits without failing, for a build made on purpose), `permissions` (`want`, `unwanted`, read from the binary
  manifest), `abis` (exactly these), `libs` (carried by every shipped ABI), `max_entry_bytes`.
