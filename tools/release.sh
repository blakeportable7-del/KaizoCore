#!/usr/bin/env bash
# Build the sideload APK for a release and keep what a crash report from it needs.
#
#   tools/release.sh [--respin]  -> dist/KaizoCore-<versionName>.apk, its .sha256, dist/latest.json,
#                                   -mapping.txt.gz and -symbols/, and a RELEASE-NOTES.md stub when dist has none
#
# docs/RELEASING.md is the whole checklist; this script is its BUILD step. It refuses a dirty tree, a versionCode that
# did not move in the release commit (a phone on a test build of that code would never be offered the release) and an
# APK that would replace a published one; --respin ships the same code again, on purpose. It runs the full unit suite
# with no build cache, the ROM and RAM-dump tests on the real dumps, and counts the results itself, builds under the
# shared Gradle lock, signs with the release key once it is pinned (you type its password when apksigner asks),
# checks the signers and the lineage, checks every native library is 16 KB aligned and liblibretrodroid.so stripped,
# emits dist/latest.json for the in-app GitHub Releases update check, and keeps the R8 mapping and the unstripped
# libraries (rc32 audit P2 #6, #7, #8, P3 #11, #12, #104, #105). Does not tag, push or upload anything: the GitHub
# release is a deliberate act on the repo page, with the .apk, .sha256 and latest.json attached and the notes pasted in.
#
# Publish it as the LATEST release, never a pre-release (the command is printed at the end). The README's download badge
# and the repo page's Releases card both follow "latest"; while every release was a pre-release they had none, so the
# badge fell through to the long list with each APK folded away under its notes, and a visitor saw no download at all
# (2026-10-01). The notes open with the download link for the same reason.
set -euo pipefail
cd "$(dirname "$0")/.."

RESPIN=""
[ "${1:-}" = "--respin" ] && RESPIN="--respin"

# Convert an existing directory to a Windows-native forward-slash path under Git Bash so Java/Python read it reliably.
to_host_path() {
  (cd "$1" 2>/dev/null && (pwd -W 2>/dev/null || pwd))
}

# Normalize caller-provided directory env vars (e.g. Git Bash /c/... paths) for native Windows Java/Python.
for var in JAVA_HOME ANDROID_HOME ANDROID_SDK_ROOT IRONMON_ROMS IRONMON_DUMPS; do
  val="${!var:-}"
  if [ -n "$val" ] && [ -d "$val" ]; then
    host_val="$(to_host_path "$val" || true)"
    [ -n "$host_val" ] && export "$var=$host_val"
  fi
done

# Resolve and validate Python 3.8+ (skipping 0-byte Windows Store stubs). Override with KAIZOCORE_PYTHON if needed.
check_python() {
  local cand="$1"
  [ -n "$cand" ] || return 1
  { [ -x "$cand" ] || command -v "$cand" >/dev/null 2>&1; } \
    && "$cand" -c "import sys; assert sys.version_info >= (3, 8)" >/dev/null 2>&1
}

PYTHON_BIN=""
if [ -n "${KAIZOCORE_PYTHON:-}" ]; then
  check_python "$KAIZOCORE_PYTHON" \
    || { echo "REFUSED: KAIZOCORE_PYTHON ($KAIZOCORE_PYTHON) is not a usable Python 3.8+ interpreter"; exit 1; }
  PYTHON_BIN="$KAIZOCORE_PYTHON"
else
  SDK_HINT="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-${LOCALAPPDATA:+${LOCALAPPDATA}/Android/Sdk}}}"
  NDK_PYS=()
  if [ -n "$SDK_HINT" ] && [ -d "$SDK_HINT/ndk" ]; then
    for p in "$SDK_HINT"/ndk/*/toolchains/llvm/prebuilt/windows-x86_64/python3/python.exe; do
      [ -f "$p" ] && NDK_PYS+=("$p")
    done
  fi
  for cand in python python3 ${NDK_PYS[@]+"${NDK_PYS[@]}"}; do
    if check_python "$cand"; then
      PYTHON_BIN="$cand"
      break
    fi
  done
fi
[ -n "$PYTHON_BIN" ] || { echo "REFUSED: Python 3.8+ not found (install Python 3 or set KAIZOCORE_PYTHON)"; exit 1; }

# Gradle 8.7 requires JDK 21 (fails on JDK 25). Reuse release_checks.py JDK discovery if JAVA_HOME is unset.
if [ -z "${JAVA_HOME:-}" ]; then
  DETECTED_JAVA="$("$PYTHON_BIN" -c "import os, sys; sys.path.insert(0, 'tools'); import release_checks as rc; sys.stdout.write(os.path.dirname(os.path.dirname(rc.JAVA)) if rc.JAVA else '')" | tr -d '\r')"
  if [ -n "$DETECTED_JAVA" ] && [ -d "$DETECTED_JAVA" ]; then
    export JAVA_HOME="$DETECTED_JAVA"
  fi
fi
JAVA_BIN="${JAVA_HOME:+$JAVA_HOME/bin/java}"
[ -n "$JAVA_BIN" ] || JAVA_BIN="$(command -v java || true)"
JAVA_VER=""
if [ -n "$JAVA_BIN" ]; then
  JAVA_VER="$("$JAVA_BIN" -version 2>&1 || true)"
fi
if [ -z "$JAVA_BIN" ] || ! printf '%s\n' "$JAVA_VER" | grep -Eq 'version "21([."+-])'; then
  echo "REFUSED: Gradle 8.7 requires JDK 21; set JAVA_HOME to a JDK 21 installation"
  exit 1
fi

# Make sure Gradle can locate the Android SDK even when ANDROID_HOME and local.properties are unset.
if [ -z "${ANDROID_HOME:-}" ] && [ -z "${ANDROID_SDK_ROOT:-}" ] && [ ! -f local.properties ]; then
  DETECTED_SDK="$("$PYTHON_BIN" -c "import sys; sys.path.insert(0, 'tools'); import release_checks as rc; sys.stdout.write(rc.SDK or '')" | tr -d '\r')"
  if [ -n "$DETECTED_SDK" ] && [ -d "$DETECTED_SDK" ]; then
    export ANDROID_HOME="$DETECTED_SDK"
  fi
fi

VERSION=$(grep -o 'baseVersion = "[^"]*"' app/build.gradle* | head -1 | sed 's/.*"\(.*\)"/\1/')
BUILD_ID=$(git rev-parse --short=8 HEAD 2>/dev/null || echo local)
[ -n "$VERSION" ] || { echo "versionName not found"; exit 1; }
OUT=dist; mkdir -p "$OUT"
APK="$OUT/KaizoCore-$VERSION.apk"

# Every installed KaizoCore trusts one certificate: the debug key in ~/.android/debug.keystore (rc33 audit P1 #3).
# If that file goes missing, Gradle makes a new key without a word (this script builds with -q), and an APK signed by
# any other key cannot update a single phone; the only way round is an uninstall, which deletes the player's games,
# saves and notes. Once the release key is pinned in tools/release-certs.txt (rc32 audit P2 #7, #8), the build comes
# out unsigned and tools/sign_release.py signs it with both keys after the build, apksigner asking for the release key's
# password on this terminal; docs/RELEASING.md, "The release key". So the keys, the lineage and a console for that
# password are checked before the test run, and the APK's signers and lineage before it reaches dist/.
"$PYTHON_BIN" tools/release_checks.py key || exit 1

# The real games and DS RAM dumps the ROM tests read where they lie (rc32 audit P3 #105). Without them about 25 test
# classes returned early and counted as passes, so the gate never ran run codes, the pinned builds, Play as your Pokemon's
# addresses or the DS pointer on real data. IRONMON_REQUIRE_DUMPS turns each of those returns into a failure, and
# release_checks.py tests refuses a run it did not reach.
REPO_ROOT="$(to_host_path "$(pwd)")"
COMMON_GIT_DIR="$(git rev-parse --git-common-dir 2>/dev/null || true)"
MAIN_ROOT=""
if [ -n "$COMMON_GIT_DIR" ] && [ "$(basename "$COMMON_GIT_DIR")" = ".git" ]; then
  MAIN_ROOT="$(to_host_path "$(dirname "$COMMON_GIT_DIR")" || true)"
fi
find_vendor_dir() {
  local sub="$1"
  if [ -d "$REPO_ROOT/.vendor/$sub" ] && [ -n "$(ls -A "$REPO_ROOT/.vendor/$sub" 2>/dev/null)" ]; then
    echo "$REPO_ROOT/.vendor/$sub"
  elif [ -n "$MAIN_ROOT" ] && [ -d "$MAIN_ROOT/.vendor/$sub" ] && [ -n "$(ls -A "$MAIN_ROOT/.vendor/$sub" 2>/dev/null)" ]; then
    echo "$MAIN_ROOT/.vendor/$sub"
  else
    echo "$REPO_ROOT/.vendor/$sub"
  fi
}
export IRONMON_ROMS="${IRONMON_ROMS:-$(find_vendor_dir roms)}"
export IRONMON_DUMPS="${IRONMON_DUMPS:-$(find_vendor_dir dumps)}"
export IRONMON_REQUIRE_DUMPS=1
for d in "$IRONMON_ROMS" "$IRONMON_DUMPS"; do
  [ -d "$d" ] && [ -n "$(ls -A "$d" 2>/dev/null)" ] \
    || { echo "REFUSED: $d is missing or empty: the release gate runs the ROM and RAM-dump tests on it"; exit 1; }
done
echo "== dumps: $IRONMON_ROMS, $IRONMON_DUMPS"

"$PYTHON_BIN" tools/release_checks.py pre "$VERSION" $RESPIN

# The shared Gradle lock (if several workers build on one PC): taken here, freed on exit or interrupt only if we took it.
LOCK_BASE="${TEMP:-${TMPDIR:-/tmp}}"
LOCK="${KAIZOCORE_GRADLE_LOCK:-$LOCK_BASE/kaizocore-gradle.lock}"
LOCK_PARENT="$(dirname "$LOCK")"
[ -d "$LOCK_PARENT" ] || { echo "REFUSED: lock parent directory $LOCK_PARENT does not exist"; exit 1; }
GOT_LOCK=0
release_lock() { if [ "$GOT_LOCK" = 1 ]; then rm -f "$LOCK/owner"; rmdir "$LOCK" 2>/dev/null || true; GOT_LOCK=0; fi; }
trap release_lock EXIT
trap 'release_lock; exit 130' INT
trap 'release_lock; exit 143' TERM
for i in $(seq 1 720); do
  if mkdir "$LOCK" 2>/dev/null; then
    GOT_LOCK=1
    echo "tools/release.sh $VERSION" > "$LOCK/owner"
    break
  fi
  sleep 5
done
[ "$GOT_LOCK" = 1 ] || { echo "REFUSED: the Gradle lock at $LOCK stayed busy for an hour"; exit 1; }

echo "== tests, uncached: a test that comes back from the cache proves nothing about this tree"
# cleanTest does not reach the app's two unit-test variants (its test task only runs them), so they are cleaned by name:
# a variant left up to date from an earlier run, the dumps unset, would be counted with its early returns (P3 #105).
TEST_EXIT=0
./gradlew --no-build-cache cleanTest :app:cleanTestDebugUnitTest :app:cleanTestReleaseUnitTest test --console=plain -q -PbuildId=$BUILD_ID || TEST_EXIT=$?
"$PYTHON_BIN" tools/release_checks.py tests
[ "$TEST_EXIT" -eq 0 ] || { echo "REFUSED: Gradle test run exited with status $TEST_EXIT"; exit 1; }

echo "== build $VERSION+$BUILD_ID"
OUTPUTS=app/build/outputs/apk/release
BUILT=$OUTPUTS/app-release.apk
# Either name may be left from an earlier build signed the other way; neither may be taken for this build's.
rm -f "$BUILT" "$OUTPUTS/app-release-unsigned.apk"
./gradlew :app:assembleRelease --console=plain -q -PbuildId=$BUILD_ID
[ "$(git rev-parse --short=8 HEAD)" = "$BUILD_ID" ] || { echo "REFUSED: HEAD moved during the build; the APK says $BUILD_ID"; exit 1; }
"$PYTHON_BIN" tools/release_checks.py clean
# Gradle is done. The lock goes back now, not at exit: the signing step can wait for the keystore password.
release_lock

# Gradle signs with the debug key until the release key is pinned; from then on the APK comes out unsigned for signing here.
if [ -f "$OUTPUTS/app-release-unsigned.apk" ]; then
  "$PYTHON_BIN" tools/sign_release.py "$OUTPUTS/app-release-unsigned.apk" "$BUILT" || { echo "REFUSED: the release APK was not signed"; exit 1; }
fi
[ -f "$BUILT" ] || { echo "REFUSED: Gradle wrote no release APK"; exit 1; }
"$PYTHON_BIN" tools/release_checks.py signing "$BUILT" || exit 1
"$PYTHON_BIN" tools/check_apk_libs.py "$BUILT" || { echo "REFUSED: a native library above would fail on a phone"; exit 1; }
cp "$BUILT" "$APK"
"$PYTHON_BIN" -c "import hashlib, os, sys; p = sys.argv[1]; h = hashlib.sha256(open(p, 'rb').read()).hexdigest(); open(p + '.sha256', 'w', encoding='utf-8', newline='\n').write('%s  %s\n' % (h, os.path.basename(p)))" "$APK"

# What reading a crash report from this build needs: R8's mapping for the Kotlin stack, and the libraries before
# stripping for a native one (rc32 audit P3 #12). Checked against the APK's own map id, so it is this build's.
gzip -c app/build/outputs/mapping/release/mapping.txt > "$OUT/KaizoCore-$VERSION-mapping.txt.gz"
"$PYTHON_BIN" tools/release_checks.py mapping "$APK" "$OUT/KaizoCore-$VERSION-mapping.txt.gz"
SYMS=app/build/intermediates/merged_native_libs/release/mergeReleaseNativeLibs/out/lib
[ -d "$SYMS" ] || { echo "REFUSED: no unstripped native libraries at $SYMS"; exit 1; }
rm -rf "$OUT/KaizoCore-$VERSION-symbols"
mkdir -p "$OUT/KaizoCore-$VERSION-symbols"
for abi in arm64-v8a x86_64; do cp -r "$SYMS/$abi" "$OUT/KaizoCore-$VERSION-symbols/"; done
# A core built here (tools/cores/build_core.py) ships stripped; its symbol table is kept beside its record, with the same
# build id, and goes in instead of the stripped copy above (the melonDS core since rc34).
for sym in libretrodroid/cores/*/symbols/*/*.so; do
  [ -f "$sym" ] || continue
  abi=$(basename "$(dirname "$sym")")
  cp "$sym" "$OUT/KaizoCore-$VERSION-symbols/$abi/"
done
echo "== $APK"
cat "$APK.sha256"
"$PYTHON_BIN" tools/release_checks.py manifest "$APK" "$OUT/latest.json" $RESPIN || exit 1
echo "== kept: $OUT/KaizoCore-$VERSION-mapping.txt.gz and $OUT/KaizoCore-$VERSION-symbols/ (never attach them)"

REPO=blakeportable7-del/KaizoCore
DL="https://github.com/$REPO/releases/download/v$VERSION"
# In MiB, the unit GitHub's own asset list shows (wc -c is POSIX across Linux, macOS and Git Bash).
SIZE_MB=$(( $(wc -c < "$APK") / 1048576 ))
if [ ! -f "$OUT/RELEASE-NOTES.md" ]; then
cat > "$OUT/RELEASE-NOTES.md" <<EOF
# KaizoCore $VERSION (beta)

### [Download KaizoCore-$VERSION.apk]($DL/KaizoCore-$VERSION.apk) ($SIZE_MB MB)

Or get it from [willowcreek.group/kaizocore](https://willowcreek.group/kaizocore). Checksum: [KaizoCore-$VERSION.apk.sha256]($DL/KaizoCore-$VERSION.apk.sha256)

Install: download the .apk, allow installs from your browser or file manager when Android asks, open it.
Verify: the SHA-256 in the .sha256 file must match \`sha256sum KaizoCore-$VERSION.apk\`.
You need your own game dumps. Nothing here contains, links or fetches a ROM.

## Changed

-

## Known issues

-
EOF
echo "== notes stub: $OUT/RELEASE-NOTES.md (fill in Changed / Known issues before attaching)"
fi
echo "== publish atomically as a draft first so latest.json never points at a half-uploaded APK (--latest, no --prerelease):"
echo "gh release create v$VERSION \"$APK\" \"$APK.sha256\" \"$OUT/latest.json\" --repo $REPO --title \"KaizoCore $VERSION (beta)\" --notes-file \"$OUT/RELEASE-NOTES.md\" --target <public-snapshot-40-char-sha> --draft"
echo "gh release view v$VERSION --repo $REPO --json assets"
echo "gh release edit v$VERSION --repo $REPO --draft=false --latest"
