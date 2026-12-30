# Releasing KaizoCore

The whole release, in order. Each step has bitten once when it was skipped or done out of order. Publishing (the
GitHub release, the public source, the wiki and the site) happens only when the release owner gives the go-ahead, in one sitting.
(rc32 audit P3 #103: the steps used to live in five places.)

## Environment & portable paths

The release scripts discover tools automatically from standard environment variables and OS defaults, with zero hardcoded user folders:

- `JAVA_HOME`: JDK 21 (Gradle 8.7 requires JDK 21 and fails on JDK 25).
- `ANDROID_HOME` or `ANDROID_SDK_ROOT` (or `local.properties` `sdk.dir=`): Android SDK with `build-tools/34.0.0`, `platforms/android-34`, and NDK `26.1.10909125`. Override build-tools with `ANDROID_BUILD_TOOLS`.
- `IRONMON_ROMS` and `IRONMON_DUMPS`: defaults to `.vendor/roms` and `.vendor/dumps` in the current checkout or main worktree. `tools/release.sh` always sets `IRONMON_REQUIRE_DUMPS=1`.
- `KAIZOCORE_DEBUG_KEYSTORE`: defaults to `~/.android/debug.keystore` (the original players key pinned in `tools/release-certs.txt`). Applies to `tools/sign_release.py` (`--setup` and post-rotation releases); before a release key is pinned, Gradle always signs from `~/.android/debug.keystore`.
- `KAIZOCORE_RELEASE_KEYSTORE`: defaults to `~/keys/kaizocore-release.p12` (key alias override: `KAIZOCORE_RELEASE_ALIAS`, default `kaizocore`).
- `KAIZOCORE_PYTHON` / `KAIZOCORE_GRADLE_LOCK`: optional overrides for Python 3.8+ and the Gradle lock path.
- `KAIZOCORE_SITE_DIR`: required for `tools/site_bump.py` unless `--site <path-to-Saturday>` is passed on the command line.

## Before

1. **Keep what crash reports need.** `dist/KaizoCore-<version>-mapping.txt.gz` and `dist/KaizoCore-<version>-symbols/`
   exist for the last release (release.sh writes them since rc34; rc32's mapping is kept in the main checkout's dist/;
   rc33's was lost and can only be rebuilt from 4a248501 if its pg_map_id comes out bdfe229).
2. **The keys are backed up off this PC** (owner step, RC33-P1 #3; "The release key" below). Every installed KaizoCore
   trusts the debug key in `~/.android/debug.keystore`, and once the release key is made, every phone on Android 9 or
   later that takes a release signed with it trusts that one; a lost key means its players have to uninstall, which
   deletes their games and saves.
3. **One release commit** carries the new `versionCode` and `baseVersion` in app/build.gradle.kts, and nothing after
   it. A build made after the bump carries the release's code and is never offered the release (P2 #6), so the code
   moves only in the commit you release; release.sh refuses otherwise. The tree must be clean (if your main checkout
   carries a local-only `.debug` suffix edit in `app/build.gradle.kts`, run `tools/release.sh` from a clean `git worktree`
   or temporarily stash that local edit).
4. **Notes.** Move the last release's `dist/RELEASE-NOTES.md` aside (release.sh refuses to reuse it). Write this
   release's in `docs/RELEASE-NOTES.md` and `docs/wiki/Release-notes.md`, with the wiki's current-download lines.
   Review NOTICE's release conditions.

## Build

5. `bash tools/release.sh` in the worktree that holds the release commit (`--respin` only to ship the same versionCode
   again, on purpose). It takes the shared Gradle lock, runs the full suite uncached and counts the results from the
   JUnit XML (write the counts into QA-RC<n>.md), builds the release APK, checks the signers, checks every native library
   is 16 KB aligned and liblibretrodroid.so stripped (tools/check_apk_libs.py), writes and validates `dist/latest.json`
   for the GitHub Releases update check, and keeps the R8 mapping and the unstripped libraries beside the APK. About
   fifteen minutes, more now that the ROM tests run.
   The suite runs on the real dumps (P3 #105): release.sh points IRONMON_ROMS and IRONMON_DUMPS at the main checkout's
   `.vendor/roms` and `.vendor/dumps` (or what they are already set to) and refuses when either is missing or empty, and
   sets IRONMON_REQUIRE_DUMPS=1, under which a ROM or RAM-dump test fails where it used to return when a file it needs is
   missing (the games with no dump yet are listed in each module's test `Dumps.kt`, NOT_YET). It refuses a run whose
   DumpsTest did not see that variable.
   Once the release key is pinned, **run release.sh yourself in a console window** (Windows Terminal or PowerShell): after
   the build, apksigner asks for the release key's password ("The release key" below). Until then it signs with the debug
   key as before.
6. Check the APK: `aapt2 dump badging` gives the new versionCode, `<version>+<HEAD8>`, native code arm64-v8a and
   x86_64, and no required camera feature.

## QA

7. On the emulator (cold boot, `-memory 4096`, one adb driver at a time): install the release APK over the public
   build with data in place; open Play on a Game Boy, a GBA and a DS game; NEW RUN stamps the new version; logcat has
   no FATAL, ANR or VerifyError (PlayScreen sits at the ART verifier's method size limit). The first release signed with
   the release key also takes the device checks under "The release key" below. The in-app update needs the build on
   GitHub Releases (and on `willowcreek.group` one last time for `rc43`), so it is step 15.
8. `dist/RELEASE-NOTES.md`: the download line first, Changed and Known issues filled in.

## Publish (owner go-ahead)

9. Merge the branch into `master` in your local `KaizoCore-dev` checkout, tag `v<version>`, and push both to `origin` (private).
10. Public source: a fresh shallow clone of `blakeportable7-del/KaizoCore`, its files replaced by
    `git -C <path-to-KaizoCore-dev> archive master`; check the file counts and that no ROM, BIOS, key, RogueMon, or
    export-ignored internal file is in it; commit `"KaizoCore <version>"`; push normally (never force push: `public/master`
    blocks force pushes and deletion).
    The archive leaves out the Heart & Soul comfort ROM work and internal working notes by export-ignore
    (`tools/hns/.gitattributes`, `.gitattributes`: the patches, `mgba/`, `build.sh`, the BPS/UPS tools, `layout_check.py`,
    `docs/HNS-KAIZO.md`, internal AI workflow docs). Check `git ls-files tools/hns` in the snapshot lists only
    `.gitattributes`, `gen_tracker.py`, `item_names.py` and `layout.py`.
11. Publish the GitHub release **atomically** (upload all three assets to a draft first so
    `/releases/latest/download/latest.json` never 404s or points at a half-uploaded APK, then publish as `--latest`).
    Never `--prerelease`. Never attach the mapping or the symbols:

    ```bash
    gh release create v<version> \
      dist/KaizoCore-<version>.apk \
      dist/KaizoCore-<version>.apk.sha256 \
      dist/latest.json \
      --repo blakeportable7-del/KaizoCore \
      --title "KaizoCore <version> (beta)" \
      --notes-file dist/RELEASE-NOTES.md \
      --target <the-snapshot-full-40-char-sha> \
      --draft
    gh release view v<version> --repo blakeportable7-del/KaizoCore --json assets
    gh release edit v<version> --repo blakeportable7-del/KaizoCore --draft=false --latest
    ```

    `curl -sI https://github.com/blakeportable7-del/KaizoCore/releases/latest` must point at the new tag.
    (`v1.0.0-rc43` MUST include `dist/latest.json` too so phones updated to `rc43` get `"You have the newest build."`
    when tapping **Check now**.)
12. Wiki: clone KaizoCore.wiki.git, copy the changed `docs/wiki/*.md` in, commit, push.
13. Legacy site (`willowcreek.group`) bridge vs GitHub-only releases:
    - **`rc43` (one-time bridge release only):** Wild `rc42` phones still read `willowcreek.group/kaizocore/latest.json`.
      First run step 15 Direction 2 (GitHub-to-GitHub self-update check) against the live `v1.0.0-rc43` GitHub release
      while no wild phones are offered it yet. Once that passes (and step 9 is pushed to `KaizoCore-dev` `master`),
      send the signed `dist/KaizoCore-1.0.0-rc43.apk`, its `.sha256`, and its version to Blake; Blake runs `git pull`
      on `KaizoCore-dev` `master`, places both files in `dist/`, and runs `tools/site_bump.py` + WCG deploy so `rc43`
      is offered one last time on `willowcreek.group`.
    - **`rc44` and later (standard GitHub-only flow):** Skip `willowcreek.group` and `tools/site_bump.py`. Step 11 is
      the live update offer for every phone on `rc43` and newer. (After `rc44` ships from GitHub, let Blake know so he
      can point the `willowcreek.group/kaizocore` download button at the GitHub Releases page while keeping
      `willowcreek.group/kaizocore/latest.json` serving the `rc43` bridge for any straggling `rc42` phones.)

## Verify

14. Verify the live GitHub Releases endpoints using the app's exact GET request and headers:
    - `curl -sSL -D - -H "User-Agent: KaizoCore" -H "Accept: application/json" -H "Cache-Control: no-cache" https://github.com/blakeportable7-del/KaizoCore/releases/latest/download/latest.json`
      must follow the GitHub redirect chain (`releases/latest/download/latest.json` -> `releases/download/v<version>/latest.json`
      -> `release-assets.githubusercontent.com` or `objects.githubusercontent.com`) to HTTP 200 and print valid JSON
      naming the new `versionCode`, `version`, `bytes`, `sha256`, and GitHub `apk` URL.
    - The `apk` URL inside `latest.json` must resolve (one redirect to GitHub's asset host) to the built APK's exact
      byte length and SHA-256; `notes` must answer HTTP 200 and `page` (`/releases/latest`) must redirect to the new
      release's HTTP 200 page.
    - **For the `rc43` bridge release only:** after Blake deploys `willowcreek.group`, also verify
      `willowcreek.group/kaizocore/latest.json`, the site APK hash, the old APK 301, and the WCG audit function.
15. **A phone takes it the way players will, before the release is announced anywhere** (P3 #86: until rc34 this path
    was only ever run against stand-ins). On a phone or emulator running the **previous public release**, with a run,
    saves and settings in it: More, Backup and info, Updates, Check now, Update. That is the real path: `latest.json`
    from GitHub Releases, the APK download with its size and SHA-256 checked, then Android's installer. The app must
    come back as the new `<version>+<HEAD8>` with the run, saves and settings kept, and Check now must then say
    "You have the newest build." A copy installed with adb has no installer of record, so Android asks to confirm this one
    update; a copy that updated itself before does not ask. If it fails, roll back immediately (below) before announcing.
    - **For `rc43` (first release on the new key and GitHub updater), test BOTH directions and log in `VERIFY.md`:**
      1. **Direction 2 (GitHub -> GitHub, before Blake touches `willowcreek.group`):** With real `v1.0.0-rc43`
         (`versionCode 58`) and `dist/latest.json` published on GitHub, build a local test APK with `versionCode 57`
         from `HEAD~1` (the commit on `master` right before the `rc43` `versionCode = 58` bump, which already carries
         the GitHub updater and pinned `tools/release-certs.txt` + `tools/release.lineage`) using
         `-Pironmon.testVersion=1.0.0-rc42-ghcheck` (note: `-Pironmon.testVersion` overrides only `versionName`, never
         `versionCode`). Verify `aapt2 dump badging` reports `versionCode='57'`, sign with `tools/sign_release.py`,
         install on real hardware/emulator with saves, then run **More -> Backup and info -> Updates -> Check now -> Update**.
         Confirm it follows real GitHub redirects, verifies size and SHA-256, installs real `1.0.0-rc43+<HEAD8>`
         (`versionCode 58`) with saves intact, and **Check now** then says "You have the newest build."
      2. **Direction 1 (`rc42` -> `rc43` via `willowcreek.group`):** On Android 8 and Android 9+ running public `rc42`,
         run **Check now -> Update** after Blake deploys `rc43`, verify v3 key rotation lineage and data preserved,
         verify **Check now** on `rc43` reaches GitHub and says "You have the newest build.", and confirm Android 9+
         refuses a debug-only build (`-Pironmon.debugSigned=true`).
16. `docs/QA-RC<n>.md`: Shipped, with the test counts, step 15's versionName and what it kept, and what was not checked
    on a phone.

## Rollback

- **GitHub Releases (`rc43` and later):** Do BOTH steps immediately so new checks stop seeing the broken release AND
  open prompts / manual downloads cannot fetch the broken APK (hitting 404 / `Why.GONE` instead):
  1. Repoint GitHub's `latest` release to the previous good tag:
     `gh release edit v<previous-version> --repo blakeportable7-del/KaizoCore --latest`
  2. Unpublish the broken release to draft:
     `gh release edit v<broken-version> --repo blakeportable7-del/KaizoCore --draft`
  (If rolling back `rc43` to `v1.0.0-rc42`, GitHub `latest.json` returns 404 because `rc42` has no `latest.json` asset;
  that fails safely with no update offered.)
- **Legacy `willowcreek.group` (`rc43` bridge only):** Blake can restore the previous Netlify deploy with
  `netlify api restoreSiteDeploy`.
- Either way, a phone already on the higher `versionCode` stays there: Android refuses a lower `versionCode` without an
  uninstall. Fix forward with the next release.

## The release key

(rc32 audit P2 #7, #8; 2026-10-02: "A real release key, and a backup of it.") Until the switch, every installed
KaizoCore trusts one key: the debug key in `~/.android/debug.keystore` (Gradle reads that path directly before rotation;
after rotation, `tools/sign_release.py` can also read a relocated copy via `KAIZOCORE_DEBUG_KEYSTORE`), guarded
by AGP's public password. Whoever copies that file can sign an update that phones take, and if it is lost no phone can
take another one. The switch moves players to a private release key without stranding anyone (APK Signature Scheme v3
key rotation):

- **Android 9 and later** take the first release signed with the release key as an ordinary update, because the APK
  carries a lineage in which the debug key vouches for the release key. From then on that phone trusts the release key,
  and the debug key alone can no longer sign an update it takes (the lineage gives the debug key no rollback capability).
- **Android 8** (8.0 and 8.1) reads only the v2 signature, and that stays the debug key's in every release, so those
  phones keep updating on the debug key.
- Nobody uninstalls, and nothing changes on a player's screen.

Until you have done step 3 below, nothing changes: Gradle signs a release with the debug key and the gate checks it
exactly as before.

### Making it (once, owner-run)

1. **Make the key**, in a console window (Windows Terminal or PowerShell: Git Bash's own window shows a password as you
   type it):

   ```powershell
   mkdir "$HOME\keys"
   keytool -genkeypair -v -storetype PKCS12 -keystore "$HOME\keys\kaizocore-release.p12" -alias kaizocore -keyalg RSA -keysize 4096 -validity 10000 -dname "CN=KaizoCore"
   ```

   keytool asks for a password twice: pick a long one and put it in your password manager before anything else. The
   keystore never goes in a repo (`*.p12`, `*.jks` and `*.keystore` are ignored, and master is archived into the public
   repo), nor on OneDrive Desktop. Another place for it: set `KAIZOCORE_RELEASE_KEYSTORE` to its path.
2. **Back it up, and the debug key with it** (below), before anything is signed with it.
3. **Link it to the debug key**, in a console window, in the checkout the next release is built from:
   `python tools/sign_release.py --setup`. apksigner asks for the release key's password. It writes `tools/release.lineage`
   (the two certificates and the debug key's signature over the new one; nothing secret, and every APK signed with it
   carries a copy) and the release key's certificate SHA-256 on the `release` line of `tools/release-certs.txt`. Check
   `git diff` and commit both files.

From that commit on:

- A release build comes out unsigned (`app-release-unsigned.apk`), and release.sh signs it after the build with
  `python tools/sign_release.py`, where apksigner asks for the password on the terminal. So **run release.sh yourself**,
  from a Git Bash tab in Windows Terminal (or PowerShell). release.sh checks both keys, the lineage and that it has a
  console before the fifteen minutes of tests, and gives the Gradle lock back before it asks.
- release.sh and site_bump.py refuse an APK unless Android 8 reads the debug key, Android 9 and later read the release
  key (in the v3 block, not v3.1) and the lineage is the debug key then the release key
  (`python tools/release_checks.py signing <apk>` prints all three).
- Any other release-type build (a phone build with `-Pironmon.phone=true`, a lite one) comes out unsigned too: sign it
  with `python tools/sign_release.py <unsigned.apk> <signed.apk>` before it goes to a phone. `-Pironmon.debugSigned=true`
  signs one with the debug key instead, for an emulator that never had a release.
- A debug build no longer installs over a release on Android 9 and later: uninstall first (which deletes the data), or
  test on an emulator that never had a release.

What sign_release.py runs, checked against the apksigner 0.9 of build-tools 34.0.0 (`apksigner sign --help`, `rotate --help`):

```
# once (--setup): the lineage
apksigner rotate --out tools/release.lineage --old-signer --ks ~/.android/debug.keystore --ks-key-alias androiddebugkey --ks-pass pass:android --new-signer --ks ~/keys/kaizocore-release.p12 --ks-key-alias kaizocore
# each release: v2 by the debug key, v3 by the release key from Android 9 (API 28), with the lineage
apksigner sign --ks ~/.android/debug.keystore --ks-key-alias androiddebugkey --ks-pass pass:android --next-signer --ks ~/keys/kaizocore-release.p12 --ks-key-alias kaizocore --lineage tools/release.lineage --rotation-min-sdk-version 28 --out app-release.apk app-release-unsigned.apk
```

`--rotation-min-sdk-version 28` is the one that matters: without it apksigner puts the release key in a v3.1 block that
only Android 13 and later read, and Android 9 to 12 stay on the debug key. Plain `apksigner verify --print-certs` shows
the v3 signer only; `--max-sdk-version 27` shows what Android 8 reads, and `apksigner lineage --in <apk> --print-certs`
the lineage. tools/sign_release_test.py proves all of it with throwaway keys made at test time.

### The backups (owner)

| Key | File | Password |
|---|---|---|
| The release key | `~/keys/kaizocore-release.p12` (or `KAIZOCORE_RELEASE_KEYSTORE`) | Your password, in your password manager |
| The debug key | `~/.android/debug.keystore` (`KAIZOCORE_DEBUG_KEYSTORE` for `sign_release.py`) | `android`, AGP's public default: the file itself is the secret |

- Copy both files to **two offline drives** (two USB sticks, kept in two different places, neither of them this PC), and
  keep the release key's password in the **password manager**, with a note of where the drives are. If the password
  manager takes attachments, attach both files to that entry as a third copy.
- Open each copy once, so a bad copy is found now and not on release day:
  `keytool -list -v -keystore E:/kaizocore-release.p12 -alias kaizocore` asks for the password and must show the SHA-256
  on the `release` line of tools/release-certs.txt; `keytool -list -v -keystore E:/debug.keystore -storepass android -alias androiddebugkey`
  must show c2954523...8b07, the `players` line.
- Never in a repo, on the OneDrive desktop, in email or chat, or in a cloud folder in the clear.
- The lineage needs no backup: it is in the repo, and every APK signed with it carries it (apksigner takes such an APK
  where it takes the lineage file: `--lineage dist/KaizoCore-<version>.apk`).

What losing each one means:

- **The release key** (the file, or its password): every phone on Android 9 or later that took a release signed with it
  accepts updates from that key only, so none of them can take another update. Each of those players would have to
  uninstall, which deletes every game, save, run and note not in a KaizoCore backup, and install again. There is no way
  back: moving to another key needs this one to sign the move.
- **The debug key**: Android 8 phones read only its signature, so they can never take another update. Android 9 and
  later can still be served: minSdk 28 and v3 alone, signed by the release key with the lineage, which needs nothing from
  the debug key once it is made. Before the switch, losing it strands every player. Android Studio makes a new
  `debug.keystore` without a word when the file is missing: that is another key, and release.sh refuses it.
- **Both**: every player is stranded.

### Device checks before the first release signed with it

On the emulator (cold boot, `-memory 4096`, one adb driver at a time), once on an **Android 8.0 or 8.1 image** and once
on an **Android 9 or later image**:

1. Install the current public release (signed with the debug key alone) and give it a run, a save and settings.
2. `adb install -r` the new release, signed with the release key: it installs as an update, and the run, the save and
   the settings are still there. That is the Android 8 phone reading the debug key's v2 signature, and the Android 9 one
   following the lineage.
3. On the Android 9 or later image, `adb install -r` the same build signed with the debug key alone (built with
   `-Pironmon.debugSigned=true`, same versionCode): Android refuses it (INSTALL_FAILED_UPDATE_INCOMPATIBLE), which shows
   the phone now trusts the release key. On the Android 8 image the same APK installs: it still reads the debug key.
4. Step 15's real update on both images, once the release is on GitHub Releases (and on `willowcreek.group` one last time for `rc43`).
