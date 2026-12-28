# Flutter mirror, SDK and images

`flutter/` holds the tools that let a Flutter SDK be built from Boriken Dev's own mirrors, with nothing fetched from Google's storage or
from `flutter/flutter` while a project builds. Run each with `$AGENTS_PYTHON -I $RELEASE_OVERLAY_ROOT/flutter/<file>` or its launcher
(`flutter-mirror`, `flutter-artifacts`, `flutter-sdk`). They are standard library only and need `git`, and `gh` where they publish.

| File | Launcher | What it does |
| --- | --- | --- |
| `flutter_mirror.py` | `flutter-mirror` | Keeps a scanner-clean mirror of Flutter's `stable` and `master` branches and their tags in `Boriken-Dev/flutter`: fetches, removes what a malware or archive scanner refuses (checked with the engineering overlay's `blob-scan` skill, which it loads by path), rewrites history to match, pushes, and adds the one workflow file `flutter_images_dispatch.yml` that starts the image build. The mirror's commits are made under the machine's own `git config user.name` and `user.email`, which its SHAs depend on |
| `flutter_artifacts.py` | `flutter-artifacts` | `list`, `publish` and `fetch-tree` the engine artifacts of one engine hash as release assets of `Boriken-Dev/flutter` with a SHA-256 manifest, and `serve` them on loopback as the storage the Flutter tool downloads from (`FLUTTER_STORAGE_BASE_URL`) |
| `flutter_web_sdk.py` | `flutter-web-sdk` | `build` the web SDK from a mirror checkout with the base engine's prebuilt Dart SDK, and `publish` a derived engine release with the base assets and the rebuilt web zip |
| `flutter_sdk.py` | `flutter-sdk` | `install` an SDK from the mirrors, `update` its pin to the newest upstream commit whose engine is fully published, `verify` it on a Canoa checkout with only the mirrors reachable, and `image web`, `linux` or `windows` to build and push the container images |
| `flutter_logproxy.py` | none | A logging proxy to Google's storage: run Flutter with `FLUTTER_STORAGE_BASE_URL` pointing at it to see which files a command downloads |
| `flutter_images_dispatch.yml` | none | The workflow that `flutter_mirror.py` commits to the mirror's default branch so a build can be started by hand |

Each file's docstring is its reference (`--help` prints it). `flutter_sdk.py verify` and the `Pin for Canoa` line of `update` are Canoa's:
they run Canoa's own build steps. The rest has no project in it.

Defaults: the mirror's local state is `~/.cache/flutter_mirror` (`--state`, or `$FLUTTER_MIRROR_STATE`), the served tree is `~/.cache/flutter_artifacts/tree`
(`--tree`/`--dir`), downloads are staged in `~/.cache/flutter_artifacts/work/<engine>` (`--work`).

## Custom web SDK

With the host Dart SDK from the base engine installed in `CHECKOUT/bin/cache/dart-sdk`, run the following commands on a
clean source commit. The rewriter needs `args` 2.7.0 and `path` 1.9.1 in the pub cache, or pass the Dart source checkout's
package configuration with `--packages`. Pass `--base-zip` to use an existing copy of the published web zip.

```sh
flutter-web-sdk build --source CHECKOUT --base-engine BASE --rev BASE_COMMIT --out baseline.zip
flutter-web-sdk build --source CHECKOUT --base-engine BASE --rev PATCH_COMMIT --out patched.zip
flutter-web-sdk engine-id --base-engine BASE --source-commit PATCH_COMMIT
flutter-web-sdk publish --base-engine BASE --source-branch BRANCH --source-commit PATCH_COMMIT --web-zip patched.zip --dry-run
```

Compare the baseline with the base release before trusting the patched build. The Dart SDK revision must match `DEPS`.
The source archive uses LF checkout settings so `libraries.json` keeps its LF line endings.
The platform dills and DDC SDK are compiled from the rewritten Dart libraries. CanvasKit and Flutter JS assets are copied
from the base release, so this procedure applies to Dart-only web-engine patches. On Windows, DDC's source locations are
normalized to the published relative layout. The generated JS retains the compiler's host banner.

Set `bin/internal/engine.version` to the derived ID in a separate source commit. Publish with the same arguments without
`--dry-run`, and install the new source head using `flutter-sdk install DIR --rev HEAD_SHA`. The release manifest records
the web source branch and commit and preserves the base artifacts' hashes under the new engine path. The base
`engine_stamp.json` describes the base engine, while `bin/cache/engine.stamp` names the derived ID.
