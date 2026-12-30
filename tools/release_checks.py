"""The release gate's checks, in one place so they can be tested (tools/release_checks_test.py, sign_release_test.py).

  python tools/release_checks.py pre <version> [--respin]   tree clean, versionCode bumped in HEAD, nothing tagged
                                                            overwritten, dist's notes not the last release's
  python tools/release_checks.py key                        the keys the release will be signed with are here, before
                                                            the tests: the debug key, and the release key once pinned
  python tools/release_checks.py clean                      the tree is still the commit the APK is stamped with
  python tools/release_checks.py tests                      count every JUnit result; refuse a failure or an error, or a
                                                            run the dumps guard did not reach
  python tools/release_checks.py signing <apk>              the APK is signed the way every installed copy can take it
  python tools/release_checks.py mapping <apk> <mapping>    the mapping is the one R8 wrote for that APK
  python tools/release_checks.py manifest <apk> <out_json> [--respin]
                                                            write and validate GitHub Releases latest.json for <apk>

rc32 audit: P2 #6 (a test build carrying the release's versionCode is never offered the release), P3 #104 (a red or
cached suite passed the gate, the stamped tree was not pinned, a tagged APK could be overwritten), P3 #12 (no build's
mapping was kept, so a release stack trace could not be read), P2 #7 and #8 (the release key), P3 #105 (the ROM and
RAM-dump tests returned early and counted as passes).
"""
import datetime
import glob
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
_UNSET = object()


def _clean_env(env, name):
    return (env.get(name) or '').strip().strip('"').strip()


def _unescape_properties(value):
    """Unescape a Java .properties value (including \\\\, \\:, \\=, and \\uXXXX)."""
    out = []
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        if ch == '\\' and i + 1 < n:
            nxt = value[i + 1]
            if nxt == 'u' and i + 6 <= n and re.fullmatch(r'[0-9a-fA-F]{4}', value[i + 2:i + 6]):
                out.append(chr(int(value[i + 2:i + 6], 16)))
                i += 6
                continue
            simple = {'n': '\n', 'r': '\r', 't': '\t', 'f': '\f'}
            out.append(simple.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _parse_property_line(line):
    """Split a Java .properties line into (key, value) on the first unescaped '=' or ':'."""
    i = 0
    n = len(line)
    while i < n:
        if line[i] == '\\':
            i += 2
            continue
        if line[i] in ('=', ':'):
            return _unescape_properties(line[:i].strip()), _unescape_properties(line[i + 1:].strip())
        i += 1
    return None, None


def find_sdk(root=ROOT, env=None, platform=None):
    """Locate the Android SDK: ANDROID_HOME -> ANDROID_SDK_ROOT -> local.properties -> OS defaults."""
    use_os_home = env is None
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    for var in ('ANDROID_HOME', 'ANDROID_SDK_ROOT'):
        val = _clean_env(env, var)
        if val:
            return os.path.expanduser(val)
    props = os.path.join(root, 'local.properties')
    if os.path.isfile(props):
        found_sdk = None
        with open(props, encoding='utf-8', errors='replace') as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith('#') or line.startswith('!'):
                    continue
                key, val = _parse_property_line(line)
                if key == 'sdk.dir' and val:
                    found_sdk = val
        if found_sdk:
            return found_sdk
    candidates = []
    if platform == 'win32':
        local_app = _clean_env(env, 'LOCALAPPDATA')
        if local_app:
            candidates.append(os.path.join(local_app, 'Android', 'Sdk'))
        home = _clean_env(env, 'USERPROFILE') or _clean_env(env, 'HOME')
        if not home and use_os_home:
            home = os.path.expanduser('~')
        if home:
            candidates.append(os.path.join(home, 'AppData', 'Local', 'Android', 'Sdk'))
            candidates.append(os.path.join(home, 'Android', 'Sdk'))
    elif platform == 'darwin':
        home = _clean_env(env, 'HOME') or (os.path.expanduser('~') if use_os_home else '')
        if home:
            candidates.append(os.path.join(home, 'Library', 'Android', 'sdk'))
    else:
        home = _clean_env(env, 'HOME') or (os.path.expanduser('~') if use_os_home else '')
        if home:
            candidates.append(os.path.join(home, 'Android', 'Sdk'))
    for cand in candidates:
        if os.path.isdir(cand):
            return cand
    return None


def _version_key(name):
    """Sort stable versions above pre-release suffixes (e.g. 35.0.0 > 35.0.0-rc1 > 34.0.0)."""
    base, dash, rest = name.partition('-')
    base_nums = tuple(int(n) for n in re.findall(r'\d+', base))
    rest_nums = tuple(int(n) for n in re.findall(r'\d+', rest))
    is_stable = 0 if dash else 1
    return (base_nums, is_stable, rest_nums, name)


def find_build_tools(sdk=None, env=None):
    """Locate Android SDK build-tools: ANDROID_BUILD_TOOLS -> 34.0.0 -> highest stable version with apksigner.jar."""
    env = os.environ if env is None else env
    override = _clean_env(env, 'ANDROID_BUILD_TOOLS')
    if override:
        return os.path.expanduser(override)
    if not sdk:
        return None
    bt_root = os.path.join(sdk, 'build-tools')
    if not os.path.isdir(bt_root):
        return None
    has_jar = lambda d: os.path.isfile(os.path.join(d, 'lib', 'apksigner.jar'))
    preferred = os.path.join(bt_root, '34.0.0')
    if has_jar(preferred):
        return preferred
    found = []
    for entry in os.listdir(bt_root):
        full = os.path.join(bt_root, entry)
        if os.path.isdir(full) and has_jar(full):
            found.append((_version_key(entry), full))
    return max(found)[1] if found else None


def find_java_tool(name, env=None, platform=None):
    """Locate a JDK binary (java/keytool): JAVA_HOME/bin -> PATH -> common Windows JDK 21 paths."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    exe = name + '.exe' if platform == 'win32' else name

    def usable(path):
        try:
            if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
                return False
            if platform != 'win32' and not os.access(path, os.X_OK):
                return False
            return True
        except OSError:
            return False

    java_home = _clean_env(env, 'JAVA_HOME')
    if java_home:
        cand = os.path.join(os.path.expanduser(java_home), 'bin', exe)
        if usable(cand):
            return cand
    path_env = env.get('PATH') or ''
    if path_env:
        sep = ';' if platform == 'win32' else ':'
        for entry in path_env.split(sep):
            entry = entry.strip().strip('"')
            if entry:
                cand = os.path.join(entry, exe)
                if usable(cand):
                    return cand
    if platform == 'win32':
        local_app = _clean_env(env, 'LOCALAPPDATA')
        prog_files = _clean_env(env, 'ProgramFiles')
        patterns = []
        if local_app:
            patterns.extend([
                os.path.join(local_app, 'Programs', 'jdk-21', 'bin', exe),
                os.path.join(local_app, 'Programs', 'jdk-21*', 'bin', exe),
                os.path.join(local_app, 'Programs', 'android-studio', 'jbr', 'bin', exe),
            ])
        if prog_files:
            patterns.extend([
                os.path.join(prog_files, 'Eclipse Adoptium', 'jdk-21*', 'bin', exe),
                os.path.join(prog_files, 'Java', 'jdk-21*', 'bin', exe),
                os.path.join(prog_files, 'Android', 'Android Studio', 'jbr', 'bin', exe),
            ])
        for pat in patterns:
            for cand in sorted(glob.glob(pat), reverse=True):
                if usable(cand):
                    return cand
    return None


# ---------------------------------------------------------------------------------------------------------- signing
# rc32 audit P2 #7, #8. Every installed KaizoCore trusts the debug key in ~/.android/debug.keystore. Until the
# release key is pinned in tools/release-certs.txt, that key signs a release alone, as it always has. From then on a
# release carries both: the v2 signature by the debug key, the only one an Android 8 phone reads, and the v3 signature
# by the release key, which Android 9 and later read, with the lineage in which the debug key vouches for the release
# key. A phone holding the debug key's build takes it as an update and from then on trusts the release key.
# docs/RELEASING.md, "The release key", has the plan, the backups and what losing either key means.
CERTS = os.path.join(ROOT, 'tools', 'release-certs.txt')
LINEAGE = os.path.join(ROOT, 'tools', 'release.lineage')
SDK = find_sdk()
BUILD_TOOLS = find_build_tools(SDK)
_env_jar = _clean_env(os.environ, 'APKSIGNER_JAR')
APKSIGNER_JAR = os.path.expanduser(_env_jar) if _env_jar else (
    os.path.join(BUILD_TOOLS, 'lib', 'apksigner.jar') if BUILD_TOOLS else None
)
ZIPALIGN = os.path.join(BUILD_TOOLS, 'zipalign.exe' if os.name == 'nt' else 'zipalign') if BUILD_TOOLS else None
AAPT2 = os.path.join(BUILD_TOOLS, 'aapt2.exe' if os.name == 'nt' else 'aapt2') if BUILD_TOOLS else None
JAVA = find_java_tool('java')
KEYTOOL = find_java_tool('keytool')
DEFAULT_DEBUG_KEYSTORE = os.path.expanduser('~/.android/debug.keystore')
_env_dbg = _clean_env(os.environ, 'KAIZOCORE_DEBUG_KEYSTORE')
DEBUG_KEYSTORE = os.path.expanduser(_env_dbg) if _env_dbg else DEFAULT_DEBUG_KEYSTORE
DEBUG_ALIAS = 'androiddebugkey'
# AGP's own public default for the debug keystore; tools/release.sh has always passed it to keytool.
DEBUG_STOREPASS = 'android'
# Where the release keystore lives: outside every repo, never on OneDrive/Desktop. Paths, not secrets.
_env_rel = _clean_env(os.environ, 'KAIZOCORE_RELEASE_KEYSTORE')
RELEASE_KEYSTORE = os.path.expanduser(_env_rel) if _env_rel else os.path.expanduser('~/keys/kaizocore-release.p12')
RELEASE_ALIAS = _clean_env(os.environ, 'KAIZOCORE_RELEASE_ALIAS') or 'kaizocore'
SHA256 = re.compile(r'[0-9a-f]{64}')


def debug_override_problem(release, env=None):
    """Refuse KAIZOCORE_DEBUG_KEYSTORE pointing elsewhere before a release key is pinned: AGP still signs from ~/.android/debug.keystore."""
    if release is not None:
        return None
    raw = _clean_env(os.environ if env is None else env, 'KAIZOCORE_DEBUG_KEYSTORE')
    if not raw:
        return None
    if os.path.normcase(os.path.abspath(os.path.expanduser(raw))) != os.path.normcase(os.path.abspath(DEFAULT_DEBUG_KEYSTORE)):
        return ('KAIZOCORE_DEBUG_KEYSTORE (%s) cannot redirect Gradle signing while no release key is pinned in '
                'tools/release-certs.txt: Gradle signs pre-rotation releases from %s' % (raw, DEFAULT_DEBUG_KEYSTORE))
    return None


def pinned_certs(path=CERTS):
    """(players, release) from tools/release-certs.txt: the debug key's certificate every installed copy has, and the
    release key's, or None while none is pinned. A release line that is not a SHA-256 is an error, not "no key":
    read as empty, a pasted value with colons would quietly keep the debug key signing alone."""
    pins = {}
    for line in open(path, encoding='utf-8'):
        words = line.split('#', 1)[0].split()
        if words:
            if words[0] in pins:
                raise ValueError('%s has two %s lines' % (path, words[0]))
            pins[words[0]] = words[1] if len(words) > 1 else None
    for name in ('players', 'release'):
        if pins.get(name) is not None and not SHA256.fullmatch(pins[name]):
            raise ValueError('%s: the %s line is not a SHA-256 (64 lowercase hex digits)' % (path, name))
    if not pins.get('players'):
        raise ValueError('%s names no players certificate' % path)
    return pins['players'], pins.get('release')


def apksigner(*args, java=_UNSET, apksigner_jar=_UNSET, **kw):
    j = JAVA if java is _UNSET else java
    jar = APKSIGNER_JAR if apksigner_jar is _UNSET else apksigner_jar
    if not j or not jar or not os.path.isfile(jar):
        return subprocess.CompletedProcess([], 1, stdout='', stderr='java or apksigner.jar not found')
    return subprocess.run([j, '-jar', jar] + list(args), capture_output=True, text=True, **kw)


def read_lineage(src, java=_UNSET, apksigner_jar=_UNSET):
    """The signing lineage in [src] (a lineage file, or an APK signed with one), oldest first, as
    [{'sha': ..., 'installed_data': bool, 'rollback': bool}], or None when it has none."""
    r = apksigner('lineage', '--in', src, '--print-certs', java=java, apksigner_jar=apksigner_jar)
    if r.returncode != 0:
        return None
    signers = []
    for line in r.stdout.replace('\r', '').splitlines():
        m = re.match(r'Signer #\d+ in lineage certificate SHA-256 digest: ([0-9a-f]{64})$', line)
        if m:
            signers.append({'sha': m.group(1)})
        m = re.match(r'Has (installed data|rollback) capability *: (true|false)$', line)
        if m and signers:
            signers[-1][m.group(1).replace(' ', '_')] = m.group(2) == 'true'
    return signers or None


def _view(apk, *sdk):
    r = apksigner('verify', '-v', '--print-certs', *sdk, apk)
    out = r.stdout.replace('\r', '')
    return {'verifies': r.returncode == 0 and out.startswith('Verifies'),
            'schemes': {m.group(1): m.group(2) == 'true' for m in re.finditer(r'^Verified using (v[0-9.]+) scheme[^:\n]*: (true|false)$', out, re.M)},
            'signers': re.findall(r'^Signer[^\n]*? certificate SHA-256 digest: ([0-9a-f]{64})$', out, re.M)}


def read_signing(apk):
    """What each Android reads of [apk]'s signature, as apksigner verifies it: 'android8' (API 26 and 27, which read v2
    and know nothing of v3), 'android9' (API 28 on) and the lineage the APK carries."""
    return {'android8': _view(apk, '--max-sdk-version', '27'), 'android9': _view(apk, '--min-sdk-version', '28'),
            'lineage': read_lineage(apk)}


def signing_problem(s, players, release):
    """Why [s] (read_signing's answer) is not how a release must be signed, or None. [release] is None until the
    release key is pinned: then the debug key signs alone. Once it is pinned every release must carry the rotation, or a
    phone on Android 9 or later that already took one would refuse the next."""
    a8, a9, lin = s['android8'], s['android9'], s['lineage']
    if not a8['verifies']:
        return 'it does not verify on Android 8'
    if not a9['verifies']:
        return 'it does not verify on Android 9 and later'
    if a8['signers'] != [players]:
        return 'Android 8 reads its signer as %s, and every installed copy has %s' % (', '.join(a8['signers']) or 'nothing', players)
    if release is None:
        if a9['signers'] != [players] or lin:
            return ('Android 9 and later read its signer as %s%s, and no release key is pinned in tools/release-certs.txt: '
                    'until one is, the debug key %s signs alone' % (', '.join(a9['signers']) or 'nothing',
                                                                    ' with a lineage' if lin else '', players))
        return None
    if a9['schemes'].get('v3.1') or not a9['schemes'].get('v3'):
        return ('its release key is not in the v3 block Android 9 to 12 read: sign with --rotation-min-sdk-version 28 '
                '(tools/sign_release.py does)')
    if a9['signers'] != [release]:
        return 'Android 9 and later read its signer as %s, not the release key %s' % (', '.join(a9['signers']) or 'nothing', release)
    if not lin or [n['sha'] for n in lin] != [players, release]:
        return ('its lineage is %s, not the debug key %s then the release key %s'
                % (' -> '.join(n['sha'] for n in lin) if lin else 'missing', players, release))
    if not lin[0].get('installed_data'):
        return "its lineage does not let a phone holding the debug key's build keep its data (installed-data capability off)"
    if lin[0].get('rollback'):
        return 'its lineage lets the debug key sign updates again (rollback capability on)'
    return None


def describe_signing(s):
    """What the release output shows after a build: each Android's signer and the lineage."""
    a8, a9 = s['android8'], s['android9']
    schemes = '+'.join(k for k in ('v2', 'v3', 'v3.1') if a9['schemes'].get(k))
    lines = ['   Android 8 (v2):         %s' % (', '.join(a8['signers']) or 'nothing'),
             '   Android 9 and later (%s): %s' % (schemes or 'none', ', '.join(a9['signers']) or 'nothing')]
    if s['lineage']:
        lines.append('   lineage:                %s' % ' -> '.join(n['sha'] for n in s['lineage']))
    return '\n'.join(lines)


def keystore_cert(path, alias=DEBUG_ALIAS, storepass=DEBUG_STOREPASS, keytool=None):
    """The SHA-256 of [alias]'s certificate in the keystore at [path], read with keytool, or None. Only for the debug
    keystore, whose password is AGP's public default: the release keystore's password is only asked for by apksigner."""
    kt = KEYTOOL if keytool is None else keytool
    if not kt or not os.path.isfile(path):
        return None
    r = subprocess.run([kt, '-list', '-v', '-keystore', path, '-storepass', storepass, '-alias', alias],
                       capture_output=True, text=True)
    m = re.search(r'SHA256:\s*([0-9A-Fa-f:]{95})', r.stdout)
    return m.group(1).replace(':', '').lower() if r.returncode == 0 and m else None


def has_console():
    """Whether apksigner can ask for a password here without showing it: standard input and output are a console window
    (Windows Terminal, PowerShell, cmd). Git Bash's own window (mintty) hands a program pipes, where Java finds no
    console and reads the password as typed, on screen; so does a run with no terminal at all."""
    if os.name != 'nt':
        return sys.stdin.isatty() and sys.stdout.isatty()
    import ctypes
    import msvcrt
    mode = ctypes.c_uint32()
    for stream in (sys.stdin, sys.stdout):
        try:
            handle = msvcrt.get_osfhandle(stream.fileno())
        except (OSError, ValueError, AttributeError):
            return False
        if not ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)):
            return False
    return True


NO_CONSOLE = ('the release key\'s password is asked for on this terminal, and this is not a console window (Git Bash\'s own '
              'window would show the password as you type it, and a script has no keyboard): run it from Windows Terminal '
              'or PowerShell, or prefix it with winpty in Git Bash')


PACKAGE = 'com.ironmonone.app'
GITHUB_REPO = 'blakeportable7-del/KaizoCore'
GITHUB_RELEASES_DOWNLOAD = 'https://github.com/%s/releases/download/' % GITHUB_REPO
GITHUB_RELEASES_TAG = 'https://github.com/%s/releases/tag/v' % GITHUB_REPO
GITHUB_RELEASES_PAGE = 'https://github.com/%s/releases/latest' % GITHUB_REPO
MANIFEST_VERSION_RE = re.compile(r'^[A-Za-z0-9.-]{1,40}$')
MANIFEST_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
MANIFEST_MAX_BYTES = 16 * 1024
_DOT_SEGMENT_RE = re.compile(r'/\.\.?(?:/|$)')
_MISSING = object()


def tool_problem(need_zipalign=False, need_aapt2=False, java=_UNSET, keytool=_UNSET, apksigner_jar=_UNSET,
                 zipalign=_UNSET, aapt2=_UNSET):
    """Why the JDK/SDK signing and packaging tools are not usable here, or None."""
    java = JAVA if java is _UNSET else java
    keytool = KEYTOOL if keytool is _UNSET else keytool
    apksigner_jar = APKSIGNER_JAR if apksigner_jar is _UNSET else apksigner_jar
    zipalign = ZIPALIGN if zipalign is _UNSET else zipalign
    aapt2 = AAPT2 if aapt2 is _UNSET else aapt2
    if not java or not os.path.isfile(java):
        return 'java not found: install JDK 21 and set JAVA_HOME (or add JDK 21 bin to PATH)'
    if not keytool or not os.path.isfile(keytool):
        return 'keytool not found: install JDK 21 and set JAVA_HOME (or add JDK 21 bin to PATH)'
    if not apksigner_jar or not os.path.isfile(apksigner_jar):
        return ('apksigner.jar not found at %s: install Android SDK build-tools 34.0.0 and set ANDROID_HOME '
                'or ANDROID_BUILD_TOOLS' % (apksigner_jar or '<unset>'))
    if need_zipalign and (not zipalign or not os.path.isfile(zipalign)):
        return ('zipalign not found at %s: install Android SDK build-tools 34.0.0 and set ANDROID_HOME '
                'or ANDROID_BUILD_TOOLS' % (zipalign or '<unset>'))
    if need_aapt2 and (not aapt2 or not os.path.isfile(aapt2)):
        return ('aapt2 not found at %s: install Android SDK build-tools 34.0.0 and set ANDROID_HOME '
                'or ANDROID_BUILD_TOOLS' % (aapt2 or '<unset>'))
    return None


def key_problem(players, release, debug_keystore=DEBUG_KEYSTORE, release_keystore=RELEASE_KEYSTORE, lineage=LINEAGE,
                console=None, java=_UNSET, keytool=_UNSET, apksigner_jar=_UNSET, zipalign=_UNSET):
    """Why the release could not be signed, checked before fifteen minutes of tests, or None."""
    why = tool_problem(need_zipalign=release is not None, java=java, keytool=keytool,
                       apksigner_jar=apksigner_jar, zipalign=zipalign)
    if why:
        return why
    kt = KEYTOOL if keytool is _UNSET else keytool
    if keystore_cert(debug_keystore, keytool=kt) != players:
        return '%s is missing or is not the key players have. Restore it from the backup first.' % debug_keystore
    if release is None:
        return None
    if not os.path.isfile(release_keystore):
        return ('the release key is pinned and its keystore is not at %s: plug in the backup, or point '
                'KAIZOCORE_RELEASE_KEYSTORE at it' % release_keystore)
    chain = read_lineage(lineage, java=java, apksigner_jar=apksigner_jar) if os.path.isfile(lineage) else None
    if not chain or [n['sha'] for n in chain] != [players, release]:
        return '%s is not the lineage from the debug key to the pinned release key' % lineage
    if not (has_console() if console is None else console):
        return NO_CONSOLE
    return None


# ----------------------------------------------------------------------------------------------------- dumps guard
# rc32 audit P3 #105: tools/release.sh points IRONMON_ROMS and IRONMON_DUMPS at the dumps and sets IRONMON_REQUIRE_DUMPS,
# under which a ROM or RAM-dump test fails where it used to return. Each module's DumpsTest prints DUMPS_REQUIRED when
# the variable reached its test JVM; if Gradle ever stopped passing it on, the guard would be off with no sign of it.
GUARDED_MODULES = ('app', 'tracker-gba', 'tracker-nds')


def guard_missing(root):
    """The modules whose tests ran without the dumps guard, read from DumpsTest's results (every variant's)."""
    missing = []
    for mod in GUARDED_MODULES:
        found = glob.glob(os.path.join(root, mod, 'build', 'test-results', '**', 'TEST-*.DumpsTest.xml'), recursive=True)
        if not found or not all('DUMPS_REQUIRED' in open(p, encoding='utf-8', errors='replace').read() for p in found):
            missing.append(mod)
    return missing


def git(repo, *args):
    return subprocess.run(['git', '-C', repo] + list(args), capture_output=True, text=True)


def dirty(repo):
    """Why the tree is not clean, or None. Untracked files under dist/ are the release's own output."""
    if git(repo, 'diff', '--quiet').returncode != 0 or git(repo, 'diff', '--cached', '--quiet').returncode != 0:
        return 'the tree has uncommitted changes: commit or stash them, so the APK is the commit it is stamped with'
    untracked = [l for l in git(repo, 'ls-files', '--others', '--exclude-standard').stdout.splitlines() if not l.startswith('dist/')]
    if untracked:
        return 'untracked files would go into the build: %s' % ', '.join(untracked[:5])
    return None


def version_code_moved_at_head(repo, gradle='app/build.gradle.kts'):
    """Why the versionCode must move in the release commit, or None (P2 #6)."""
    last = git(repo, 'log', '-1', '--format=%H', '-G', r'versionCode = ', '--', gradle).stdout.strip()
    head = git(repo, 'rev-parse', 'HEAD').stdout.strip()
    if not last:
        return 'no commit ever set the versionCode in %s' % gradle
    if last != head:
        code = re.search(r'versionCode = (\d+)', open(os.path.join(repo, gradle), encoding='utf-8').read())
        return ('builds made since %s carry versionCode %s and would never be offered this release: bump it in the '
                'commit you release (or pass --respin to ship this code again)' % (last[:8], code.group(1) if code else '?'))
    return None


def overwrite(repo, version, dist='dist'):
    """Why the release would replace a published one, or None."""
    if git(repo, 'rev-parse', '-q', '--verify', 'refs/tags/v' + version).returncode == 0:
        return 'tag v%s exists: that release is published, so its APK is not rebuilt over' % version
    if os.path.exists(os.path.join(repo, dist, 'KaizoCore-%s.apk' % version)):
        return '%s/KaizoCore-%s.apk exists: move it aside first' % (dist, version)
    return None


def stale_notes(version, path):
    """Why dist's notes are the last release's, or None (P2 #116: rc33's notes started from rc32's file)."""
    if not os.path.exists(path):
        return None
    first = open(path, encoding='utf-8').readline().strip()
    if first != '# KaizoCore %s (beta)' % version:
        return '%s is still the notes for "%s": write this release\'s' % (path, first.lstrip('# '))
    return None


def junit_counts(root):
    """Tests, failures, errors and skipped over every JUnit XML under root's build/test-results."""
    t = f = e = s = 0
    for p in glob.glob(os.path.join(root, '**', 'build', 'test-results', '**', 'TEST-*.xml'), recursive=True):
        head = open(p, encoding='utf-8', errors='replace').read(4000)
        m = re.search(r'<testsuite [^>]*>', head)
        if not m:
            continue
        tag = m.group(0)
        def num(attr):
            a = re.search(r'\b%s="(\d+)"' % attr, tag)
            return int(a.group(1)) if a else 0
        t += num('tests'); f += num('failures'); e += num('errors'); s += num('skipped')
    return t, f, e, s


def dex_map_id(apk):
    """The pg-map-id R8 stamps into the APK's dex marker, or None."""
    with zipfile.ZipFile(apk) as z:
        for n in z.namelist():
            if re.fullmatch(r'classes\d*\.dex', n):
                m = re.search(rb'"pg-map-id":"([0-9a-f]+)"', z.read(n))
                if m:
                    return m.group(1).decode()
    return None


def mapping_map_id(mapping):
    opener = gzip.open if mapping.endswith('.gz') else open
    with opener(mapping, 'rt', encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line.startswith('#'):
                break
            m = re.match(r'# pg_map_id: ([0-9a-f]+)', line)
            if m:
                return m.group(1)
    return None


def mapping_mismatch(apk, mapping):
    """Why [mapping] is not the one R8 wrote for [apk], or None (P3 #12)."""
    a, m = dex_map_id(apk), mapping_map_id(mapping)
    if a is None:
        return '%s carries no pg-map-id' % apk
    if m is None:
        return '%s carries no pg_map_id' % mapping
    if not a.startswith(m) and not m.startswith(a):
        return 'the mapping is %s, the APK was built with %s' % (m, a)
    return None


# ---------------------------------------------------------------------------------------------- GitHub Releases manifest
def _plain_url(url):
    if any(ord(c) <= 0x20 or ord(c) == 0x7f or c == '\\' for c in url):
        return False
    path = url.split('?', 1)[0].split('#', 1)[0]
    low = path.lower()
    return not _DOT_SEGMENT_RE.search(path) and '%2e' not in low and '%2f' not in low and '%5c' not in low


def _strict_pos_int(val):
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def badging(apk, aapt2=_UNSET):
    """The APK's (package, versionCode, versionName) as aapt2 reads them."""
    bin_path = AAPT2 if aapt2 is _UNSET else aapt2
    if not bin_path or not os.path.isfile(bin_path):
        raise ValueError('aapt2 not found at %s' % (bin_path or '<unset>'))
    r = subprocess.run([bin_path, 'dump', 'badging', apk], capture_output=True, text=True, encoding='utf-8', errors='replace')
    stdout = r.stdout or ''
    stderr = r.stderr or ''
    if r.returncode != 0:
        raise ValueError('aapt2 failed on %s: %s' % (apk, (stderr or stdout).strip()))
    m = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", stdout)
    if not m:
        raise ValueError('aapt2 could not read the package line of %s' % apk)
    return m.group(1), int(m.group(2)), m.group(3)


def gradle_version(root=ROOT, gradle='app/build.gradle.kts'):
    """Read (versionCode, baseVersion) from app/build.gradle.kts."""
    with open(os.path.join(root, gradle), encoding='utf-8') as f:
        text = f.read()
    m_code = re.search(r'versionCode = (\d+)', text)
    m_ver = re.search(r'baseVersion = "([^"]+)"', text)
    if not m_code or not m_ver:
        raise ValueError('%s does not define both versionCode and baseVersion' % gradle)
    return int(m_code.group(1)), m_ver.group(1)


def sha256_file(path):
    """Stream-hash [path] as lowercase 64-char hex SHA-256."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def parse_sha256_sidecar(text, expected_filename):
    """Parse a standard single-line '<sha256>  <filename>' sidecar. Returns (sha, None) or (None, why)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) != 1:
        return None, 'expected one line in %s.sha256, found %d' % (expected_filename, len(lines))
    tokens = lines[0].split()
    if len(tokens) != 2:
        return None, '%s.sha256 must have "<sha256>  <filename>" format' % expected_filename
    if not SHA256.fullmatch(tokens[0]):
        return None, '%s.sha256 hash is not 64 lowercase hex digits: %r' % (expected_filename, tokens[0])
    if tokens[1].lstrip('*') != expected_filename:
        return None, '%s.sha256 names %r, expected %r' % (expected_filename, tokens[1], expected_filename)
    return tokens[0], None


def read_existing_manifest(path):
    """Read an existing latest.json file. Returns _MISSING if absent, 'corrupt' if unreadable/null/non-dict, else dict."""
    if not os.path.exists(path):
        return _MISSING
    if os.path.isdir(path):
        return 'directory'
    try:
        with open(path, encoding='utf-8-sig') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return 'corrupt'
    return data if isinstance(data, dict) else 'corrupt'


def stale_manifest(gradle_code, path, respin=False):
    """Fail-fast preflight on an existing dist/latest.json before running tests/build, or None."""
    existing = read_existing_manifest(path)
    if existing is _MISSING:
        return None
    if existing == 'directory':
        return '%s is a directory, not a manifest file' % path
    if not isinstance(existing, dict) or not _strict_pos_int(existing.get('versionCode')):
        if not respin:
            return '%s is malformed: inspect or remove it (or pass --respin)' % path
        return None
    old_code = existing['versionCode']
    if gradle_code < old_code:
        return '%s already names versionCode %d, above app/build.gradle.kts (%d)' % (path, old_code, gradle_code)
    if gradle_code == old_code and not respin:
        return ('%s already names versionCode %d: move it aside or bump versionCode '
                '(or pass --respin)' % (path, old_code))
    return None


def build_manifest(package, apk_code, apk_name, gradle_code, gradle_ver, apk_filename, apk_bytes, apk_sha,
                   published=None, sha256_file_hash=_UNSET, existing=_MISSING, respin=False):
    """Validate release inputs and build the flat GitHub Releases latest.json dict. Returns (manifest, None) or (None, why)."""
    if package != PACKAGE:
        return None, 'the APK package is %s, not %s' % (package, PACKAGE)
    if not _strict_pos_int(apk_code) or not _strict_pos_int(gradle_code):
        return None, 'versionCode must be a positive integer (got apk=%r gradle=%r)' % (apk_code, gradle_code)
    if apk_code != gradle_code:
        return None, 'the APK says versionCode %d and app/build.gradle.kts says %d' % (apk_code, gradle_code)
    if not isinstance(gradle_ver, str) or not MANIFEST_VERSION_RE.fullmatch(gradle_ver):
        return None, 'version %r must match [A-Za-z0-9.-]{1,40} (no "+" in baseVersion)' % (gradle_ver,)
    if not isinstance(apk_name, str) or not apk_name.startswith(gradle_ver + '+'):
        return None, 'the APK versionName is %r, not a stamped build of %s' % (apk_name, gradle_ver)
    commit = apk_name[len(gradle_ver) + 1:]
    if not re.fullmatch(r'[0-9a-f]{7,40}', commit):
        return None, 'the APK versionName %s is a local build, not a commit-stamped release' % apk_name
    want_file = 'KaizoCore-%s.apk' % gradle_ver
    if apk_filename != want_file:
        return None, 'the APK filename is %s, expected %s' % (apk_filename, want_file)
    if not _strict_pos_int(apk_bytes):
        return None, 'APK size must be a positive integer (got %r)' % (apk_bytes,)
    if not isinstance(apk_sha, str) or not SHA256.fullmatch(apk_sha):
        return None, 'APK SHA-256 is not 64 lowercase hex digits: %r' % (apk_sha,)
    if sha256_file_hash is None:
        return None, '%s.sha256 is missing: generate the sidecar checksum first' % apk_filename
    if sha256_file_hash is not _UNSET and sha256_file_hash != apk_sha:
        return None, '%s.sha256 says %s, the APK hashes to %s' % (apk_filename, sha256_file_hash, apk_sha)
    if existing is not _MISSING:
        if existing == 'directory':
            return None, 'manifest destination is a directory'
        if not isinstance(existing, dict) or not _strict_pos_int(existing.get('versionCode')):
            if not respin:
                return None, 'existing latest.json is malformed: inspect or remove it (or pass --respin)'
        else:
            old_code = existing['versionCode']
            old_sha = existing.get('sha256')
            if apk_code < old_code:
                return None, 'existing latest.json already names versionCode %d, above this APK\'s %d' % (old_code, apk_code)
            if apk_code == old_code and old_sha != apk_sha and not respin:
                return None, ('existing latest.json already names versionCode %d with another APK: bump versionCode '
                              'or pass --respin' % apk_code)
    pub = published if published is not None else datetime.date.today().isoformat()
    if not isinstance(pub, str) or not MANIFEST_DATE_RE.fullmatch(pub):
        return None, 'published date %r is not YYYY-MM-DD' % (pub,)
    apk_url = '%sv%s/%s' % (GITHUB_RELEASES_DOWNLOAD, gradle_ver, apk_filename)
    notes_url = GITHUB_RELEASES_TAG + gradle_ver
    page_url = GITHUB_RELEASES_PAGE
    for label, u in (('apk', apk_url), ('notes', notes_url), ('page', page_url)):
        if not _plain_url(u):
            return None, '%s URL is not a clean token: %r' % (label, u)
    manifest = {
        'app': 'KaizoCore',
        'versionCode': apk_code,
        'version': gradle_ver,
        'published': pub,
        'apk': apk_url,
        'bytes': apk_bytes,
        'sha256': apk_sha,
        'notes': notes_url,
        'page': page_url,
    }
    encoded = (json.dumps(manifest, indent=2) + '\n').encode('utf-8')
    if len(encoded) > MANIFEST_MAX_BYTES:
        return None, 'latest.json is %d bytes, over UpdateCheck.MAX_BODY (%d)' % (len(encoded), MANIFEST_MAX_BYTES)
    return manifest, None


def write_manifest(out_path, manifest):
    """Write [manifest] as UTF-8 LF JSON (no BOM) atomically via a unique temp file + os.replace."""
    if os.path.isdir(out_path):
        raise ValueError('%s is a directory, not a manifest file' % out_path)
    abs_out = os.path.abspath(out_path)
    parent = os.path.dirname(abs_out)
    os.makedirs(parent, exist_ok=True)
    data = (json.dumps(manifest, indent=2) + '\n').encode('utf-8')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=parent, prefix='.latest-', suffix='.tmp', delete=False) as f:
            tmp = f.name
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, abs_out)
    except Exception:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ''
    if cmd == 'pre':
        version, respin = argv[2], '--respin' in argv
        try:
            g_code, _ = gradle_version(ROOT)
            manifest_why = stale_manifest(g_code, os.path.join(ROOT, 'dist', 'latest.json'), respin=respin)
        except (OSError, ValueError) as exc:
            manifest_why = str(exc)
        for why in (dirty(ROOT), None if respin else version_code_moved_at_head(ROOT), None if respin else overwrite(ROOT, version),
                    stale_notes(version, os.path.join(ROOT, 'dist', 'RELEASE-NOTES.md')), manifest_why):
            if why:
                print('REFUSED: ' + why)
                return 1
        if respin:
            print('WARNING: --respin: phones on an earlier build of this versionCode are not offered this one')
        return 0
    if cmd == 'key':
        players, release = pinned_certs()
        why = (tool_problem(need_zipalign=release is not None, need_aapt2=True)
               or debug_override_problem(release)
               or key_problem(players, release))
        if why:
            print('REFUSED: ' + why)
            return 1
        print('== signing: ' + ('the debug key, alone (no release key pinned in tools/release-certs.txt)' if release is None else
                                'the debug key for Android 8 and the release key %s from Android 9 on; apksigner asks for '
                                'its password after the build' % release))
        return 0
    if cmd == 'clean':
        why = dirty(ROOT)
        if why:
            print('REFUSED: ' + why)
            return 1
        return 0
    if cmd == 'tests':
        t, f, e, s = junit_counts(ROOT)
        print('== tests: %d run, %d failures, %d errors, %d skipped (for the QA record)' % (t, f, e, s))
        if t == 0 or f or e:
            print('REFUSED: the suite is not green')
            return 1
        if os.environ.get('IRONMON_REQUIRE_DUMPS') == '1':
            missing = guard_missing(ROOT)
            if missing:
                print('REFUSED: IRONMON_REQUIRE_DUMPS did not reach the tests of %s, so their ROM and dump tests may have '
                      'returned early again (DumpsTest printed no DUMPS_REQUIRED)' % ', '.join(missing))
                return 1
        return 0
    if cmd == 'signing':
        why = tool_problem(need_zipalign=False)
        if why:
            print('REFUSED: ' + why)
            return 1
        players, release = pinned_certs()
        s = read_signing(argv[2])
        print(describe_signing(s))
        why = signing_problem(s, players, release)
        if why:
            print('REFUSED: %s is not signed the way every installed copy can take it: %s' % (argv[2], why))
            return 1
        print('== signed as every installed copy can take it (%s)' % ('debug key alone' if release is None else
                                                                      'debug key for Android 8, release key from Android 9'))
        return 0
    if cmd == 'mapping':
        why = mapping_mismatch(argv[2], argv[3])
        if why:
            print('REFUSED: ' + why)
            return 1
        print('== mapping %s matches the APK' % mapping_map_id(argv[3]))
        return 0
    if cmd == 'manifest':
        if len(argv) < 4:
            print('REFUSED: usage: release_checks.py manifest <apk> <out_json> [--respin]')
            return 2
        extra_flags = [a for a in argv[4:] if a != '--respin']
        if extra_flags:
            print('REFUSED: unrecognized argument(s): %s' % ', '.join(extra_flags))
            return 2
        apk_path, out_json = argv[2], argv[3]
        respin = '--respin' in argv[4:]
        why = tool_problem(need_aapt2=True)
        if why:
            print('REFUSED: ' + why)
            return 1
        if not os.path.isfile(apk_path):
            print('REFUSED: APK not found at %s' % apk_path)
            return 1
        if os.path.isdir(out_json):
            print('REFUSED: %s is a directory, not a manifest file' % out_json)
            return 1
        try:
            players, release = pinned_certs()
            why_sig = signing_problem(read_signing(apk_path), players, release)
            if why_sig:
                print('REFUSED: %s is not signed the way every installed copy can take it: %s' % (apk_path, why_sig))
                return 1
            pkg, apk_code, apk_name = badging(apk_path)
            g_code, g_ver = gradle_version(ROOT)
            apk_bytes = os.path.getsize(apk_path)
            apk_sha = sha256_file(apk_path)
            sidecar = apk_path + '.sha256'
            sha_sidecar = None
            if os.path.isfile(sidecar):
                with open(sidecar, encoding='utf-8', errors='replace') as f:
                    sha_sidecar, why_sc = parse_sha256_sidecar(f.read(), os.path.basename(apk_path))
                if why_sc:
                    print('REFUSED: ' + why_sc)
                    return 1
            existing = read_existing_manifest(out_json)
            manifest, why = build_manifest(
                package=pkg, apk_code=apk_code, apk_name=apk_name,
                gradle_code=g_code, gradle_ver=g_ver,
                apk_filename=os.path.basename(apk_path),
                apk_bytes=apk_bytes, apk_sha=apk_sha,
                sha256_file_hash=sha_sidecar, existing=existing, respin=respin,
            )
            if why:
                print('REFUSED: ' + why)
                return 1
            write_manifest(out_json, manifest)
        except (OSError, ValueError) as exc:
            print('REFUSED: %s' % exc)
            return 1
        print('== manifest %s: KaizoCore %s (versionCode %d, %d bytes, sha256 %s)' % (
            out_json, manifest['version'], manifest['versionCode'], manifest['bytes'], manifest['sha256']))
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
