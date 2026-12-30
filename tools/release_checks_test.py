#!/usr/bin/env python3
"""release_checks.py's refusals (rc32 audit P2 #6, #7, #8, P3 #12, #104, #105), on a throwaway git repo. The signing
rules run here on apksigner's readings as read_signing reports them; tools/sign_release_test.py runs them on real APKs
signed with throwaway keys.

    python tools/release_checks_test.py
"""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_checks as rc  # noqa: E402


def run(repo, *args):
    subprocess.run(['git', '-C', repo] + list(args), check=True, capture_output=True)


def write(repo, rel, text):
    p = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def commit(repo, msg):
    run(repo, 'add', '-A')
    run(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.com', 'commit', '-q', '-m', msg)


def main():
    failures = []

    def expect(name, why, refused):
        if bool(why) != refused:
            failures.append('%s: %s' % (name, why or 'passed'))

    repo = tempfile.mkdtemp(prefix='relchk')
    try:
        run(repo, 'init', '-q')
        write(repo, 'app/build.gradle.kts', 'versionCode = 42\n')
        commit(repo, 'rc33')
        write(repo, 'app/build.gradle.kts', 'versionCode = 43\n')
        commit(repo, 'release rc34')
        expect('the versionCode moved in the release commit', rc.version_code_moved_at_head(repo), refused=False)
        expect('a clean tree', rc.dirty(repo), refused=False)
        write(repo, 'README.md', 'later\n')
        commit(repo, 'a fix after the bump')
        expect('builds after the bump carry its code', rc.version_code_moved_at_head(repo), refused=True)
        write(repo, 'README.md', 'edited\n')
        expect('an uncommitted change', rc.dirty(repo), refused=True)
        run(repo, 'checkout', '-q', '--', 'README.md')
        write(repo, 'stray.txt', 'x')
        expect('an untracked file', rc.dirty(repo), refused=True)
        os.remove(os.path.join(repo, 'stray.txt'))
        write(repo, 'dist/notes.md', 'x')
        expect("dist/ is the release's own output", rc.dirty(repo), refused=False)
        expect('no notes yet', rc.stale_notes('1.0.0-rc34', os.path.join(repo, 'dist', 'RELEASE-NOTES.md')), refused=False)
        write(repo, 'dist/RELEASE-NOTES.md', '# KaizoCore 1.0.0-rc33 (beta)\n\nold\n')
        expect("the last release's notes", rc.stale_notes('1.0.0-rc34', os.path.join(repo, 'dist', 'RELEASE-NOTES.md')), refused=True)
        write(repo, 'dist/RELEASE-NOTES.md', '# KaizoCore 1.0.0-rc34 (beta)\n\nnew\n')
        expect("this release's notes", rc.stale_notes('1.0.0-rc34', os.path.join(repo, 'dist', 'RELEASE-NOTES.md')), refused=False)
        expect('nothing published yet', rc.overwrite(repo, '1.0.0-rc34'), refused=False)
        write(repo, 'dist/KaizoCore-1.0.0-rc34.apk', 'apk')
        expect('an APK already in dist', rc.overwrite(repo, '1.0.0-rc34'), refused=True)
        os.remove(os.path.join(repo, 'dist', 'KaizoCore-1.0.0-rc34.apk'))
        run(repo, 'tag', 'v1.0.0-rc34')
        expect('a tagged release', rc.overwrite(repo, '1.0.0-rc34'), refused=True)

        # The suite is read from its XML, every module's.
        for mod, (t, f, e, s) in {'app': (10, 0, 0, 1), 'tracker-gba': (5, 1, 0, 0)}.items():
            write(repo, '%s/build/test-results/test/TEST-x.xml' % mod,
                  '<?xml version="1.0"?>\n<testsuite name="x" tests="%d" skipped="%d" failures="%d" errors="%d">\n</testsuite>\n' % (t, s, f, e))
        if rc.junit_counts(repo) != (15, 1, 0, 1):
            failures.append('junit counts: %s' % (rc.junit_counts(repo),))

        # The mapping kept beside the APK is the one R8 wrote for it.
        apk = os.path.join(repo, 'x.apk')
        with zipfile.ZipFile(apk, 'w') as z:
            z.writestr('classes.dex', b'dex\n035\0...~~R8{"backend":"dex","pg-map-id":"bdfe229","r8-mode":"full"}')
        good = os.path.join(repo, 'm.txt.gz')
        with gzip.open(good, 'wt', encoding='utf-8') as f:
            f.write('# compiler: R8\n# pg_map_id: bdfe229\n# pg_map_hash: SHA-256 x\nandroid.A -> a:\n')
        bad = os.path.join(repo, 'old.txt')
        write(repo, 'old.txt', '# compiler: R8\n# pg_map_id: 1234567\nandroid.A -> a:\n')
        expect('the matching mapping', rc.mapping_mismatch(apk, good), refused=False)
        expect("another build's mapping", rc.mapping_mismatch(apk, bad), refused=True)

        # The pins (P2 #7, #8): tools/release-certs.txt as committed, and as --setup leaves it.
        players, release = rc.pinned_certs()
        if players != 'c2954523b48a0b59e96e56cdd35cb8048469245f78a50a6e797c0a06a8608b07':
            failures.append('the committed players pin is %s' % players)
        P, R = 'c' * 64, 'e' * 64
        certs = os.path.join(repo, 'certs.txt')
        for text, want in (('# x\nplayers %s\nrelease\n' % P, (P, None)), ('players %s\nrelease %s  # pinned\n' % (P, R), (P, R))):
            write(repo, 'certs.txt', text)
            if rc.pinned_certs(certs) != want:
                failures.append('pins read from %r: %s' % (text, rc.pinned_certs(certs)))
        for text in ('players %s\nrelease E E\n' % P, 'players %s\nrelease %s\n' % (P, 'EE:' * 31 + 'EE'), 'release %s\n' % R,
                     'players %s\nrelease\nrelease %s\n' % (P, R)):
            write(repo, 'certs.txt', text)
            try:
                rc.pinned_certs(certs)
                failures.append('a malformed pins file was read: %r' % text)
            except ValueError:
                pass

        # What each Android reads of a signature, as read_signing reports it.
        def signed(a8, a9=None, lineage=None, v31=False, caps=None, v3=None):
            def view(who, v3):
                return {'verifies': who is not None, 'schemes': {'v2': True, 'v3': v3, 'v3.1': v31}, 'signers': [who] if who else []}
            chain = [dict({'sha': c, 'installed_data': True, 'rollback': False}, **(caps if i == 0 and caps else {}))
                     for i, c in enumerate(lineage or [])]
            return {'android8': view(a8, False), 'android9': view(a8 if a9 is None else a9, bool(lineage) if v3 is None else v3),
                    'lineage': chain or None}
        today, rotated = signed(P), signed(P, R, [P, R])
        expect('today: the debug key alone, nothing pinned', rc.signing_problem(today, P, None), refused=False)
        expect('an unknown key, nothing pinned', rc.signing_problem(signed('0' * 64), P, None), refused=True)
        expect('nothing that verifies', rc.signing_problem(signed(None), P, None), refused=True)
        expect('a rotation, nothing pinned', rc.signing_problem(rotated, P, None), refused=True)
        expect('the rotation to the pinned key', rc.signing_problem(rotated, P, R), refused=False)
        expect('the debug key alone, once pinned', rc.signing_problem(today, P, R), refused=True)
        expect('a rotation to an unknown key', rc.signing_problem(signed(P, '0' * 64, [P, '0' * 64]), P, R), refused=True)
        expect('the release key alone, no lineage', rc.signing_problem(signed(R, R), P, R), refused=True)
        expect('Android 8 reading the release key', rc.signing_problem(signed(R, R, [P, R]), P, R), refused=True)
        expect('the release key in v3.1 only (no --rotation-min-sdk-version 28)',
               rc.signing_problem(signed(P, R, [P, R], v31=True), P, R), refused=True)
        expect('Android 9 reading the release key with no lineage', rc.signing_problem(signed(P, R, v3=True), P, R), refused=True)
        expect('a lineage with a third key in it', rc.signing_problem(signed(P, R, ['0' * 64, P, R]), P, R), refused=True)
        expect('a lineage that drops the data', rc.signing_problem(signed(P, R, [P, R], caps={'installed_data': False}), P, R), refused=True)
        expect('a lineage that lets the debug key back in', rc.signing_problem(signed(P, R, [P, R], caps={'rollback': True}), P, R), refused=True)

        # The dumps guard (P3 #105) reached every guarded module's tests, every variant's.
        def result(path, out):
            write(repo, path, '<?xml version="1.0"?>\n<testsuite name="DumpsTest" tests="3">\n<system-out><![CDATA[%s]]></system-out>\n</testsuite>\n' % out)
        for mod in rc.GUARDED_MODULES:
            result('%s/build/test-results/test/TEST-com.x.DumpsTest.xml' % mod, 'DUMPS_REQUIRED roms=r dumps=d\n')
        if rc.guard_missing(repo):
            failures.append('the guard reached every module: %s' % rc.guard_missing(repo))
        result('app/build/test-results/testReleaseUnitTest/TEST-com.x.DumpsTest.xml', '')
        if rc.guard_missing(repo) != ['app']:
            failures.append('a variant the guard did not reach: %s' % rc.guard_missing(repo))
        os.remove(os.path.join(repo, 'tracker-nds/build/test-results/test/TEST-com.x.DumpsTest.xml'))
        if rc.guard_missing(repo) != ['app', 'tracker-nds']:
            failures.append('a module whose DumpsTest never ran: %s' % rc.guard_missing(repo))

        # Portable SDK, build-tools and JDK discovery (PR 1: no machine-specific paths).
        sdk_env = os.path.join(repo, 'sdk-env')
        sdk_root = os.path.join(repo, 'sdk-root')
        sdk_props = os.path.join(repo, 'sdk-props')
        sdk_uni = os.path.join(repo, 'Jos\u00e9-sdk')
        local_app = os.path.join(repo, 'localapp')
        sdk_default = os.path.join(local_app, 'Android', 'Sdk')
        darwin_home = os.path.join(repo, 'mac-home')
        darwin_sdk = os.path.join(darwin_home, 'Library', 'Android', 'sdk')
        linux_home = os.path.join(repo, 'lin-home')
        linux_sdk = os.path.join(linux_home, 'Android', 'Sdk')
        for d in (sdk_env, sdk_root, sdk_props, sdk_uni, sdk_default, darwin_sdk, linux_sdk):
            os.makedirs(d, exist_ok=True)
        escaped = sdk_props.replace('\\', '\\\\').replace(':', '\\:')
        escaped_uni = sdk_uni.replace('\\', '\\\\').replace(':', '\\:').replace('\u00e9', '\\u00e9')
        write(repo, 'local.properties', '# comment\nsdk.dir=%s\nsdk.dir: %s\n' % (escaped, escaped_uni))
        if rc.find_sdk(repo, env={'ANDROID_HOME': '"%s"' % sdk_env, 'ANDROID_SDK_ROOT': sdk_root, 'LOCALAPPDATA': local_app}, platform='win32') != sdk_env:
            failures.append('find_sdk should prefer ANDROID_HOME and strip surrounding quotes')
        if rc.find_sdk(repo, env={'ANDROID_SDK_ROOT': sdk_root, 'LOCALAPPDATA': local_app}, platform='win32') != sdk_root:
            failures.append('find_sdk should prefer ANDROID_SDK_ROOT over local.properties')
        if os.path.normpath(rc.find_sdk(repo, env={'LOCALAPPDATA': local_app}, platform='win32') or '') != os.path.normpath(sdk_uni):
            failures.append('find_sdk should decode \\uXXXX escapes, colon syntax, and last-wins in local.properties: %s' % rc.find_sdk(repo, env={'LOCALAPPDATA': local_app}, platform='win32'))
        os.remove(os.path.join(repo, 'local.properties'))
        if os.path.normpath(rc.find_sdk(repo, env={'LOCALAPPDATA': local_app}, platform='win32') or '') != os.path.normpath(sdk_default):
            failures.append('find_sdk should fall back to LOCALAPPDATA/Android/Sdk on Windows')
        if os.path.normpath(rc.find_sdk(repo, env={'HOME': darwin_home}, platform='darwin') or '') != os.path.normpath(darwin_sdk):
            failures.append('find_sdk should find ~/Library/Android/sdk on macOS')
        if os.path.normpath(rc.find_sdk(repo, env={'HOME': linux_home}, platform='linux') or '') != os.path.normpath(linux_sdk):
            failures.append('find_sdk should find ~/Android/Sdk on Linux')
        empty_home = os.path.join(repo, 'empty-home')
        os.makedirs(empty_home, exist_ok=True)
        if rc.find_sdk(repo, env={'LOCALAPPDATA': empty_home, 'USERPROFILE': empty_home, 'HOME': empty_home}, platform='win32') is not None:
            failures.append('find_sdk should return None when no SDK exists')

        # Build-tools discovery: ANDROID_BUILD_TOOLS > 34.0.0 > highest stable numeric version with apksigner.jar.
        bt_sdk = os.path.join(repo, 'bt-sdk')
        for ver, has_jar in (('9.0.0', True), ('33.0.2', True), ('35.0.0', False), ('35.0.0-rc1', True)):
            d = os.path.join(bt_sdk, 'build-tools', ver, 'lib')
            os.makedirs(d, exist_ok=True)
            if has_jar:
                write(repo, os.path.join('bt-sdk', 'build-tools', ver, 'lib', 'apksigner.jar'), 'jar')
        if os.path.normpath(rc.find_build_tools(bt_sdk, env={'ANDROID_BUILD_TOOLS': '"/custom/bt"'}) or '') != os.path.normpath('/custom/bt'):
            failures.append('find_build_tools should honor ANDROID_BUILD_TOOLS override and strip quotes')
        if os.path.normpath(rc.find_build_tools(bt_sdk, env={}) or '') != os.path.normpath(os.path.join(bt_sdk, 'build-tools', '35.0.0-rc1')):
            failures.append('find_build_tools should pick highest numeric version with apksigner.jar: %s' % rc.find_build_tools(bt_sdk, env={}))
        write(repo, os.path.join('bt-sdk', 'build-tools', '35.0.0', 'lib', 'apksigner.jar'), 'jar')
        if os.path.normpath(rc.find_build_tools(bt_sdk, env={}) or '') != os.path.normpath(os.path.join(bt_sdk, 'build-tools', '35.0.0')):
            failures.append('find_build_tools should prefer stable 35.0.0 over 35.0.0-rc1: %s' % rc.find_build_tools(bt_sdk, env={}))
        write(repo, os.path.join('bt-sdk', 'build-tools', '34.0.0', 'lib', 'apksigner.jar'), 'jar')
        if os.path.normpath(rc.find_build_tools(bt_sdk, env={}) or '') != os.path.normpath(os.path.join(bt_sdk, 'build-tools', '34.0.0')):
            failures.append('find_build_tools should prefer tested 34.0.0 even when 35.0.0 has apksigner.jar')
        if rc.find_build_tools(empty_home, env={}) is not None:
            failures.append('find_build_tools should return None when no build-tools exist')

        # JDK tool discovery: JAVA_HOME/bin wins over PATH, skips 0-byte stubs, splits POSIX ':', checks Win fallback.
        jh = os.path.join(repo, 'jdk21')
        pdir = os.path.join(repo, 'pathbin')
        stubdir = os.path.join(repo, 'stubbin')
        win_fb = os.path.join(repo, 'winfb')
        lin_d1 = os.path.join(repo, 'lind1')
        lin_d2 = os.path.join(repo, 'lind2')
        for d in (os.path.join(jh, 'bin'), pdir, stubdir, os.path.join(win_fb, 'Programs', 'jdk-21', 'bin'), lin_d1, lin_d2):
            os.makedirs(d, exist_ok=True)
        for tool in ('java', 'keytool'):
            write(repo, os.path.join('jdk21', 'bin', tool + '.exe'), 'bin')
            write(repo, os.path.join('pathbin', tool + '.exe'), 'bin')
            write(repo, os.path.join('stubbin', tool + '.exe'), '')
            write(repo, os.path.join('winfb', 'Programs', 'jdk-21', 'bin', tool + '.exe'), 'bin')
            write(repo, os.path.join('lind2', tool), 'bin')
            got_jh = rc.find_java_tool(tool, env={'JAVA_HOME': '"%s"' % jh, 'PATH': pdir, 'LOCALAPPDATA': empty_home, 'ProgramFiles': empty_home}, platform='win32')
            if os.path.normpath(got_jh or '') != os.path.normpath(os.path.join(jh, 'bin', tool + '.exe')):
                failures.append('find_java_tool(%s) should prefer quoted JAVA_HOME/bin: %s' % (tool, got_jh))
            got_path = rc.find_java_tool(tool, env={'PATH': stubdir + ';' + pdir, 'LOCALAPPDATA': empty_home, 'ProgramFiles': empty_home}, platform='win32')
            if os.path.normpath(got_path or '') != os.path.normpath(os.path.join(pdir, tool + '.exe')):
                failures.append('find_java_tool(%s) should skip 0-byte stub and fall back to PATH: %s' % (tool, got_path))
            got_fb = rc.find_java_tool(tool, env={'PATH': empty_home, 'LOCALAPPDATA': win_fb, 'ProgramFiles': empty_home}, platform='win32')
            if os.path.normpath(got_fb or '') != os.path.normpath(os.path.join(win_fb, 'Programs', 'jdk-21', 'bin', tool + '.exe')):
                failures.append('find_java_tool(%s) should find Windows LOCALAPPDATA/Programs/jdk-21 fallback: %s' % (tool, got_fb))
            lin_p1 = os.path.splitdrive(lin_d1)[1]
            lin_p2 = os.path.splitdrive(lin_d2)[1]
            got_lin = rc.find_java_tool(tool, env={'PATH': lin_p1 + ':' + lin_p2}, platform='linux')
            if os.path.normpath(got_lin or '') != os.path.normpath(os.path.join(lin_p2, tool)):
                failures.append('find_java_tool(%s) should split POSIX colon PATH on linux: %s' % (tool, got_lin))
            got_none = rc.find_java_tool(tool, env={'PATH': empty_home, 'LOCALAPPDATA': empty_home, 'ProgramFiles': empty_home}, platform='win32')
            if got_none is not None:
                failures.append('find_java_tool(%s) should return None when missing: %s' % (tool, got_none))

        # Tool preflight inside tool_problem/key_problem and pre-pin debug keystore override refusal.
        fake_java = os.path.join(jh, 'bin', 'java.exe')
        fake_kt = os.path.join(jh, 'bin', 'keytool.exe')
        fake_jar = os.path.join(bt_sdk, 'build-tools', '34.0.0', 'lib', 'apksigner.jar')
        if rc.tool_problem(need_zipalign=False, java=fake_java, keytool=fake_kt, apksigner_jar=fake_jar, zipalign=None) is not None:
            failures.append('tool_problem should not require zipalign when need_zipalign=False')
        why_jar = rc.key_problem(P, None, java=fake_java, keytool=fake_kt, apksigner_jar=os.path.join(repo, 'missing.jar'))
        if not why_jar or 'apksigner' not in why_jar:
            failures.append('preflight should name missing apksigner.jar: %s' % why_jar)
        why_java = rc.key_problem(P, None, java=None, keytool=fake_kt, apksigner_jar=fake_jar)
        if not why_java or 'java' not in why_java:
            failures.append('preflight should name missing java: %s' % why_java)
        why_kt = rc.key_problem(P, None, java=fake_java, keytool=None, apksigner_jar=fake_jar)
        if not why_kt or 'keytool' not in why_kt:
            failures.append('preflight should name missing keytool: %s' % why_kt)
        why_za = rc.key_problem(P, R, java=fake_java, keytool=fake_kt, apksigner_jar=fake_jar, zipalign=os.path.join(repo, 'missing-zipalign'))
        if not why_za or 'zipalign' not in why_za:
            failures.append('preflight should name missing zipalign when release key is pinned: %s' % why_za)
        expect('pre-pin KAIZOCORE_DEBUG_KEYSTORE override to another path is refused',
               rc.debug_override_problem(None, {'KAIZOCORE_DEBUG_KEYSTORE': os.path.join(repo, 'other.keystore')}), refused=True)
        expect('post-pin KAIZOCORE_DEBUG_KEYSTORE override is allowed',
               rc.debug_override_problem(R, {'KAIZOCORE_DEBUG_KEYSTORE': os.path.join(repo, 'other.keystore')}), refused=False)
        expect('default debug keystore path pre-pin is allowed',
               rc.debug_override_problem(None, {'KAIZOCORE_DEBUG_KEYSTORE': rc.DEFAULT_DEBUG_KEYSTORE}), refused=False)

        # Standalone signing command and sign_release.py must report missing apksigner.jar, not fake verify/lineage failures.
        env_no_jar = dict(os.environ, APKSIGNER_JAR=os.path.join(repo, 'missing.jar'))
        r_sig = subprocess.run([sys.executable, os.path.join(rc.ROOT, 'tools', 'release_checks.py'), 'signing', apk],
                               capture_output=True, text=True, env=env_no_jar)
        if r_sig.returncode != 1 or 'apksigner' not in r_sig.stdout:
            failures.append('release_checks.py signing should report missing apksigner.jar: %s' % r_sig.stdout)
        pinned_certs = os.path.join(repo, 'pinned-certs.txt')
        write(repo, 'pinned-certs.txt', 'players %s\nrelease %s\n' % (P, R))
        r_sr = subprocess.run([sys.executable, os.path.join(rc.ROOT, 'tools', 'sign_release.py'), apk, os.path.join(repo, 'out.apk'),
                               '--certs', pinned_certs, '--lineage', os.path.join(repo, 'missing.lineage')],
                              capture_output=True, text=True, env=env_no_jar)
        if r_sr.returncode != 1 or 'apksigner' not in r_sr.stdout:
            failures.append('sign_release.py should report missing apksigner.jar before lineage error: %s' % r_sr.stdout)
        same_apk = os.path.join(repo, 'same.apk')
        write(repo, 'same.apk', 'keep-me')
        r_same = subprocess.run([sys.executable, os.path.join(rc.ROOT, 'tools', 'sign_release.py'), same_apk, same_apk,
                                 '--certs', pinned_certs, '--lineage', os.path.join(repo, 'missing.lineage')],
                                capture_output=True, text=True)
        if r_same.returncode != 1 or not os.path.isfile(same_apk):
            failures.append('sign_release.py must refuse in-place unsigned==signed without deleting input')

        # dist/latest.json manifest generation, sidecar parsing, preflight, and CLI validation (rc43 PR 2).
        why_aapt2 = rc.tool_problem(need_aapt2=True, java=fake_java, keytool=fake_kt, apksigner_jar=fake_jar,
                                    aapt2=os.path.join(repo, 'missing-aapt2'))
        if not why_aapt2 or 'aapt2' not in why_aapt2:
            failures.append('tool_problem should name missing aapt2 when need_aapt2=True: %s' % why_aapt2)
        sha_good = 'a' * 64
        sha_other = 'b' * 64
        m_ok, why_ok = rc.build_manifest(
            package='com.ironmonone.app', apk_code=58, apk_name='1.0.0-rc43+772a16ac',
            gradle_code=58, gradle_ver='1.0.0-rc43', apk_filename='KaizoCore-1.0.0-rc43.apk',
            apk_bytes=123456789, apk_sha=sha_good, published='2026-12-16', sha256_file_hash=sha_good,
        )
        if why_ok or not m_ok:
            failures.append('valid manifest should succeed: %s' % why_ok)
        else:
            want_m = {
                'app': 'KaizoCore',
                'versionCode': 58,
                'version': '1.0.0-rc43',
                'published': '2026-12-16',
                'apk': 'https://github.com/blakeportable7-del/KaizoCore/releases/download/v1.0.0-rc43/KaizoCore-1.0.0-rc43.apk',
                'bytes': 123456789,
                'sha256': sha_good,
                'notes': 'https://github.com/blakeportable7-del/KaizoCore/releases/tag/v1.0.0-rc43',
                'page': 'https://github.com/blakeportable7-del/KaizoCore/releases/latest',
            }
            if m_ok != want_m:
                failures.append('manifest mismatch: got %r want %r' % (m_ok, want_m))
            out_json = os.path.join(repo, 'dist', 'latest.json')
            rc.write_manifest(out_json, m_ok)
            # Writing over an already-existing manifest succeeds atomically and leaves no temp file.
            rc.write_manifest(out_json, m_ok)
            raw_bytes = open(out_json, 'rb').read()
            if raw_bytes.startswith(b'\xef\xbb\xbf') or b'\r\n' in raw_bytes or not raw_bytes.endswith(b'\n'):
                failures.append('write_manifest should write UTF-8 LF without BOM')
            if len(raw_bytes) > 16 * 1024 or json.loads(raw_bytes.decode('utf-8')) != want_m:
                failures.append('write_manifest round-trip mismatch')
            # Reject writing over a directory path.
            try:
                rc.write_manifest(os.path.join(repo, 'dist'), m_ok)
                failures.append('write_manifest should reject a directory path')
            except ValueError:
                pass

        # Helpers: gradle_version, sha256_file, parse_sha256_sidecar, badging, stale_manifest, read_existing_manifest.
        gv_dir = os.path.join(repo, 'gv')
        write(gv_dir, 'app/build.gradle.kts', 'versionCode = 58\nval baseVersion = "1.0.0-rc43"\n')
        if rc.gradle_version(gv_dir) != (58, '1.0.0-rc43'):
            failures.append('gradle_version mismatch: %r' % (rc.gradle_version(gv_dir),))
        write(gv_dir, 'app/build.gradle.kts', 'versionCode = 58\n')
        try:
            rc.gradle_version(gv_dir)
            failures.append('gradle_version should fail when baseVersion is missing')
        except ValueError:
            pass
        sample_bin = os.path.join(repo, 'sample.bin')
        with open(sample_bin, 'wb') as f:
            f.write(b'hello kaizocore')
        if rc.sha256_file(sample_bin) != hashlib.sha256(b'hello kaizocore').hexdigest():
            failures.append('sha256_file mismatch: %s' % rc.sha256_file(sample_bin))
        for good_sc in ('%s  KaizoCore-1.0.0-rc43.apk\n' % sha_good, '%s *KaizoCore-1.0.0-rc43.apk\n' % sha_good):
            if rc.parse_sha256_sidecar(good_sc, 'KaizoCore-1.0.0-rc43.apk') != (sha_good, None):
                failures.append('parse_sha256_sidecar should accept %r' % good_sc)
        for bad_sc in ('', sha_good + '\n', '%s  wrong.apk\n' % sha_good, 'badhash  KaizoCore-1.0.0-rc43.apk\n',
                       '%s  KaizoCore-1.0.0-rc43.apk\nextra\n' % sha_good):
            if rc.parse_sha256_sidecar(bad_sc, 'KaizoCore-1.0.0-rc43.apk')[1] is None:
                failures.append('parse_sha256_sidecar should reject %r' % bad_sc)
        try:
            rc.badging(apk, aapt2=os.path.join(repo, 'missing-aapt2'))
            failures.append('badging should fail when aapt2 is missing')
        except ValueError:
            pass
        if rc.AAPT2 and os.path.isfile(rc.AAPT2):
            try:
                rc.badging(sample_bin)
                failures.append('badging should fail on non-APK file')
            except ValueError:
                pass

        # Preflight stale_manifest (including BOM tolerance and literal JSON null refusal).
        sm_path = os.path.join(repo, 'sm-latest.json')
        expect('stale_manifest allows missing file', rc.stale_manifest(58, sm_path), refused=False)
        with open(sm_path, 'wb') as f:
            f.write(b'\xef\xbb\xbf' + json.dumps({'versionCode': 57, 'sha256': sha_other}).encode('utf-8'))
        expect('stale_manifest tolerates BOM and allows advancing versionCode', rc.stale_manifest(58, sm_path), refused=False)
        write(repo, 'sm-latest.json', 'null\n')
        expect('stale_manifest refuses literal JSON null', rc.stale_manifest(58, sm_path), refused=True)
        expect('stale_manifest allows respin over literal JSON null', rc.stale_manifest(58, sm_path, respin=True), refused=False)
        write(repo, 'sm-latest.json', json.dumps({'versionCode': 58, 'sha256': sha_other}))
        expect('stale_manifest refuses same versionCode without respin', rc.stale_manifest(58, sm_path), refused=True)
        expect('stale_manifest allows same versionCode with respin', rc.stale_manifest(58, sm_path, respin=True), refused=False)
        write(repo, 'sm-latest.json', json.dumps({'versionCode': 59, 'sha256': sha_other}))
        expect('stale_manifest refuses higher versionCode even with respin', rc.stale_manifest(58, sm_path, respin=True), refused=True)
        expect('stale_manifest refuses directory', rc.stale_manifest(58, os.path.join(repo, 'dist')), refused=True)

        def m_why(**kw):
            base = dict(package='com.ironmonone.app', apk_code=58, apk_name='1.0.0-rc43+772a16ac',
                        gradle_code=58, gradle_ver='1.0.0-rc43', apk_filename='KaizoCore-1.0.0-rc43.apk',
                        apk_bytes=123456789, apk_sha=sha_good, published='2026-12-16', sha256_file_hash=sha_good)
            base.update(kw)
            return rc.build_manifest(**base)[1]

        expect('default published date allowed', m_why(published=None), refused=False)
        expect('invalid published date refused', m_why(published='12/16/2026'), refused=True)
        expect('debug package suffix refused', m_why(package='com.ironmonone.app.debug'), refused=True)
        expect('apk_code != gradle_code refused', m_why(apk_code=57, gradle_code=58), refused=True)
        expect('zero apk_code refused', m_why(apk_code=0, gradle_code=0), refused=True)
        expect('bool apk_code refused', m_why(apk_code=True, gradle_code=True), refused=True)
        expect('plus in baseVersion refused', m_why(gradle_ver='1.0.0+1', apk_name='1.0.0+1+772a16ac', apk_filename='KaizoCore-1.0.0+1.apk'), refused=True)
        expect('local build name refused', m_why(apk_name='1.0.0-rc43+local'), refused=True)
        expect('mismatched apk_name version refused', m_why(apk_name='1.0.0-rc42+772a16ac'), refused=True)
        expect('wrong apk filename refused', m_why(apk_filename='app-release.apk'), refused=True)
        expect('bad version characters refused', m_why(gradle_ver='1.0.0 rc43', apk_name='1.0.0 rc43+772a16ac', apk_filename='KaizoCore-1.0.0 rc43.apk'), refused=True)
        expect('zero bytes refused', m_why(apk_bytes=0), refused=True)
        expect('bool bytes refused', m_why(apk_bytes=True), refused=True)
        expect('bad sha256 refused', m_why(apk_sha='A' * 64, sha256_file_hash='A' * 64), refused=True)
        expect('missing sidecar refused', m_why(sha256_file_hash=None), refused=True)
        expect('sidecar sha256 mismatch refused', m_why(sha256_file_hash=sha_other), refused=True)
        expect('existing higher versionCode refused', m_why(existing={'versionCode': 59, 'sha256': sha_other}), refused=True)
        expect('existing same versionCode with different sha refused', m_why(existing={'versionCode': 58, 'sha256': sha_other}), refused=True)
        expect('existing same versionCode with different sha allowed on respin', m_why(existing={'versionCode': 58, 'sha256': sha_other}, respin=True), refused=False)
        expect('existing same versionCode with same sha idempotent', m_why(existing={'versionCode': 58, 'sha256': sha_good}), refused=False)
        expect('advancing from older versionCode allowed', m_why(existing={'versionCode': 57, 'sha256': sha_other}), refused=False)
        expect('corrupt existing manifest refused', m_why(existing='corrupt'), refused=True)
        expect('corrupt existing manifest allowed on respin', m_why(existing='corrupt', respin=True), refused=False)
        expect('bool existing versionCode refused', m_why(existing={'versionCode': True}), refused=True)

        # Subprocess CLI checks for release_checks.py manifest.
        rc_py = os.path.join(rc.ROOT, 'tools', 'release_checks.py')
        r_usage = subprocess.run([sys.executable, rc_py, 'manifest', apk], capture_output=True, text=True)
        if r_usage.returncode != 2 or 'usage:' not in r_usage.stdout:
            failures.append('manifest CLI should refuse missing args: rc=%d out=%r' % (r_usage.returncode, r_usage.stdout))
        r_flag = subprocess.run([sys.executable, rc_py, 'manifest', apk, os.path.join(repo, 'm.json'), '--respn'], capture_output=True, text=True)
        if r_flag.returncode != 2 or 'unrecognized' not in r_flag.stdout:
            failures.append('manifest CLI should refuse unknown flag: rc=%d out=%r' % (r_flag.returncode, r_flag.stdout))
        no_aapt_bt = os.path.join(repo, 'no-aapt-bt')
        write(repo, os.path.join('no-aapt-bt', 'lib', 'apksigner.jar'), 'jar')
        env_no_aapt = dict(os.environ, ANDROID_BUILD_TOOLS=no_aapt_bt)
        r_no_aapt = subprocess.run([sys.executable, rc_py, 'manifest', apk, os.path.join(repo, 'm.json')], capture_output=True, text=True, env=env_no_aapt)
        if r_no_aapt.returncode != 1 or 'aapt2' not in r_no_aapt.stdout:
            failures.append('manifest CLI should report missing aapt2: rc=%d out=%r' % (r_no_aapt.returncode, r_no_aapt.stdout))
        r_no_apk = subprocess.run([sys.executable, rc_py, 'manifest', os.path.join(repo, 'nope.apk'), os.path.join(repo, 'm.json')], capture_output=True, text=True)
        if r_no_apk.returncode != 1 or 'not found' not in r_no_apk.stdout:
            failures.append('manifest CLI should report missing APK: rc=%d out=%r' % (r_no_apk.returncode, r_no_apk.stdout))
        r_dir = subprocess.run([sys.executable, rc_py, 'manifest', apk, os.path.join(repo, 'dist')], capture_output=True, text=True)
        if r_dir.returncode != 1 or 'directory' not in r_dir.stdout:
            failures.append('manifest CLI should refuse directory out_json: rc=%d out=%r' % (r_dir.returncode, r_dir.stdout))

        # Static pins: no hardcoded machine paths and no Windows CRLF/pipefail traps in release.sh.
        for rel in ('tools/release_checks.py', 'tools/sign_release.py', 'tools/sign_release_test.py',
                    'tools/site_bump.py', 'tools/release.sh', 'docs/RELEASING.md'):
            raw_text = open(os.path.join(rc.ROOT, rel), encoding='utf-8').read()
            text = raw_text.lower()
            for bad in ('bepor', '/ironmonone', '\\ironmonone', 'c:/users/', 'c:\\users\\'):
                if bad in text:
                    failures.append('%s still contains hardcoded machine path token %r' % (rel, bad))
            if '\u2014' in raw_text:
                failures.append('%s contains an em dash' % rel)
        rel_sh = open(os.path.join(rc.ROOT, 'tools', 'release.sh'), encoding='utf-8').read()
        if 'print(rc.SDK' in rel_sh:
            failures.append('tools/release.sh must not use print(rc.SDK) which emits trailing CR on Windows')
        if '| head -1 | grep' in rel_sh:
            failures.append('tools/release.sh must not pipe java -version into head -1 under pipefail')
        if 'IRONMON_REQUIRE_DUMPS=1' not in rel_sh:
            failures.append('tools/release.sh must keep IRONMON_REQUIRE_DUMPS=1')
        if 'release_checks.py manifest' not in rel_sh or 'latest.json' not in rel_sh:
            failures.append('tools/release.sh must generate and publish dist/latest.json')
    finally:
        shutil.rmtree(repo, ignore_errors=True)

    for f in failures:
        print('FAIL', f)
    print('release_checks: %d failed' % len(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
